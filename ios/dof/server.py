"""Run the NPS Dawn of Fire bridge on the iOS runtime's loopback socket."""

from functools import partial
import hmac
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import sys
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from progress import LiveCheckpoint, prepare_login, submit_island_commands


LOCAL_DEVICE = "nps-ios-local"
AUTH_ROUTES = frozenset({"anon_account", "existing_accounts", "game_config", "token"})
GAME_ROUTES = frozenset({"msm2auth", "msm2rh", "nps_state", "nps_server_address"})
SERIALIZED_ORIGIN = re.compile(
    r"(?P<scheme>[a-z][a-z0-9+.-]{0,31})://"
    r"(?:[a-z0-9._-]{1,160}|\[[a-f0-9:]{2,39}\])?(?::[0-9]{1,5})?",
    re.ASCII | re.IGNORECASE,
)
AUTH_METHODS = frozenset({"GET", "POST"})
AUTH_HEADERS = frozenset({"authorization", "content-type"})
DLC_PATH = re.compile(r"[/a-zA-Z0-9_.-]{1,160}")
diagnostics = logging.getLogger("nps.dof.ios")


def is_auth_overlay_origin(origin):
    if origin in ("null", "file://"):
        return True
    if origin is None:
        return False
    match = SERIALIZED_ORIGIN.fullmatch(origin)
    # CWebViewPlugin registers the overlay scheme with WKWebView on iOS.
    return match is not None and match["scheme"].lower() == "overlay"


def seed_data(resources, state):
    state.mkdir(parents=True, exist_ok=True)
    defaults = resources / "defaults"
    for name in ("known_responses/msm2auth_10.json", "known_responses/starter_island.json",
                 "dof_entity_catalog.json"):
        destination = state / name
        if destination.is_file():
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".tmp")
        shutil.copyfile(defaults / name, temporary)
        temporary.replace(destination)


def serve(listener, data_path, resource_path):
    resources = Path(resource_path)
    support = Path(data_path) / "DoF"
    auth_prefix = "/" + (resources / "auth-path").read_text(encoding="ascii")
    with socket.socket(fileno=listener) as bound:
        host, port = bound.getsockname()
        if host != "127.0.0.1":
            raise ValueError("Dawn of Fire requires an IPv4 loopback listener.")
        seed_data(resources, support)
        os.environ["NPS_DOF_BASE_DIR"] = str(support)
        sys.path.insert(0, str(resources / "nps"))
        import dof_bridge

        dof_bridge.PORT = port
        dof_bridge.PLATFORM = "ios"
        client = json.loads((resources / "client.json").read_bytes())
        dof_bridge.CLIENT_VERSION = client["build"]
        asset_directory = resources.parent / "Data" / "Raw" / "DLC"
        catalog = resources / "dlc-catalog"
        if catalog.is_dir():
            dof_bridge.DLC_VERSION = int((catalog / "version").read_text(encoding="ascii"))
        else:
            catalog = asset_directory
            dof_bridge.DLC_VERSION = dof_bridge.CLIENT_VERSION
        dof_bridge.DLC_ADDRESS = f"http://{host}:{port}/dlc/"
        dof_bridge.TRACE_TRAFFIC = False
        dof_bridge.set_active_device(LOCAL_DEVICE)

        manifest = json.loads((catalog / "bundles.json").read_text(encoding="utf-8"))
        documents = Path(data_path).parents[2] / "Documents"
        defaults = resources / "defaults"
        order_items = json.loads((defaults / "order-items.json").read_text(encoding="utf-8"))
        upgrades = json.loads((defaults / "structure-upgrades.json").read_text(encoding="utf-8"))
        dof_bridge.PREPARE_LOGIN = partial(
            prepare_login, documents, order_items, upgrades, dof_bridge
        )
        dof_bridge.PROGRESS_COMMANDS = partial(submit_island_commands, upgrades, dof_bridge)
        checkpoint = LiveCheckpoint(documents, dof_bridge, LOCAL_DEVICE)
        documents.mkdir(parents=True, exist_ok=True)
        with (documents / "NPS-DoF-Diagnostics.txt").open("w", encoding="utf-8", buffering=1) as log:
            handler = logging.StreamHandler(log)
            diagnostics.addHandler(handler)
            diagnostics.setLevel(logging.INFO)
            try:
                diagnostics.info("Dawn of Fire %s (%s), DLC %s, structure saves; NPS %s:%s",
                                 client["version"], client["build"], dof_bridge.DLC_VERSION, host, port)
                run_bridge(bound, dof_bridge, asset_directory, catalog, manifest, auth_prefix, checkpoint)
            finally:
                diagnostics.removeHandler(handler)


def run_bridge(bound, bridge, asset_directory, catalog, manifest, auth_prefix, checkpoint):
    class LocalHandler(bridge.DofHandler):
        def auth_endpoint(self):
            path = urlsplit(getattr(self, "path", "")).path.rstrip("/")
            prefix, _, endpoint = path.rpartition("/")
            if endpoint in AUTH_ROUTES and hmac.compare_digest(
                (prefix + "/").encode("utf-8"), auth_prefix.encode("utf-8")
            ):
                return endpoint
            return None

        def route(self):
            parts = urlsplit(self.path).path.strip("/").split("/")
            if parts[0] == "dlc":
                self.send_dlc(parts)
                return
            if parts[0] == "auth" or parts[-1] in AUTH_ROUTES:
                if not self.auth_endpoint():
                    self.send_error(404)
                    return
                origin = self.headers.get("Origin")
                if origin is not None and not is_auth_overlay_origin(origin):
                    self.send_error(403)
                    return
            elif parts[-1] not in GAME_ROUTES:
                # Keep the upstream behavior for extra native game routes.
                diagnostics.info("Unmapped game route")
            with bridge._save_lock:
                super().route()

        def end_headers(self):
            if self.auth_endpoint():
                self.send_header("Vary", "Origin")
                origin = getattr(self, "headers", {}).get("Origin")
                if is_auth_overlay_origin(origin):
                    self.send_header("Access-Control-Allow-Origin", origin)
            super().end_headers()

        def do_OPTIONS(self):
            origin = self.headers.get("Origin")
            method = self.headers.get("Access-Control-Request-Method")
            headers = {
                value.strip().lower() for value in
                self.headers.get("Access-Control-Request-Headers", "").split(",") if value.strip()
            }
            if not self.auth_endpoint():
                self.send_error(404)
                return
            if not is_auth_overlay_origin(origin) or method not in AUTH_METHODS or headers - AUTH_HEADERS:
                self.send_error(403)
                return
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "GET, POST")
            if headers:
                self.send_header("Access-Control-Allow-Headers", ", ".join(sorted(headers)))
            self.end_headers()

        def _send(self, body_obj, log_note=""):
            if isinstance(body_obj, list):
                diagnostics.info("Game response types: %s", [
                    item.get("type") for item in body_obj if isinstance(item, dict)
                ])
            super()._send(body_obj, log_note)

        def send_dlc(self, parts):
            relative = "/".join(parts[1:])
            name = relative.lstrip("/")
            permitted = name in manifest or name in {"bundles.json", "Local", "Server"}
            asset = catalog / name if permitted else None
            if permitted and not asset.is_file():
                filename = "Local" if name == "Server" else name
                asset = asset_directory / filename
            if not permitted or not asset.is_file():
                diagnostics.info("DLC missing: %s", relative if DLC_PATH.fullmatch(relative) else "(invalid path)")
                self.send_error(404, "Asset unavailable in this installation")
                return
            diagnostics.info("DLC served: %s", name)
            with asset.open("rb") as content:
                self.send_response(200)
                self.send_header("Content-Type", "application/json" if name == "bundles.json"
                                 else "application/octet-stream")
                self.send_header("Content-Length", str(os.fstat(content.fileno()).st_size))
                self.end_headers()
                if self.command != "HEAD":
                    shutil.copyfileobj(content, self.wfile)

        def do_HEAD(self):
            parts = urlsplit(self.path).path.strip("/").split("/")
            if parts[0] == "dlc":
                self.send_dlc(parts)
            else:
                self.send_error(405)

        def log_request(self, code="-", size="-"):
            parts = urlsplit(getattr(self, "path", "")).path.strip("/").split("/")
            route = self.auth_endpoint()
            if route is not None:
                origin = getattr(self, "headers", {}).get("Origin")
                if origin is None:
                    origin_label = "none"
                elif origin == "null" or SERIALIZED_ORIGIN.fullmatch(origin):
                    origin_label = origin
                else:
                    origin_label = "invalid"
                diagnostics.info("%s %s %s origin=%s", self.command, route, code, origin_label)
                return
            route = parts[-1] if parts[-1] in GAME_ROUTES else "dlc" if parts[0] == "dlc" else "other"
            diagnostics.info("%s %s %s", self.command, route, code)

    class LocalServer(ThreadingHTTPServer):
        def service_actions(self):
            checkpoint.flush()

    with LocalServer(bound.getsockname(), LocalHandler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = bound
        server.server_name, server.server_port = bound.getsockname()
        server.serve_forever(poll_interval=0.25)
