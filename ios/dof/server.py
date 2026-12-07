"""Run the NPS Dawn of Fire bridge on the iOS runtime's loopback socket."""

import json
import logging
import os
from pathlib import Path
import shutil
import socket
import sys
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit


BUILD = 18537
LOCAL_DEVICE = "nps-ios-local"
LOCAL_ROUTES = frozenset({
    "anon_account", "existing_accounts", "game_config", "msm2auth", "msm2rh",
    "token", "nps_state", "nps_server_address",
})
diagnostics = logging.getLogger("nps.dof.ios")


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
        dof_bridge.CLIENT_VERSION = BUILD
        dof_bridge.DLC_VERSION = BUILD
        dof_bridge.DLC_ADDRESS = f"http://{host}:{port}/dlc/"
        dof_bridge.TRACE_TRAFFIC = False
        dof_bridge.set_active_device(LOCAL_DEVICE)

        asset_directory = resources.parent / "Data" / "Raw" / "DLC"
        manifest_file = asset_directory / "bundles.json"
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        documents = Path(data_path).parents[2] / "Documents"
        documents.mkdir(parents=True, exist_ok=True)
        with (documents / "NPS-DoF-Diagnostics.txt").open("w", encoding="utf-8", buffering=1) as log:
            handler = logging.StreamHandler(log)
            diagnostics.addHandler(handler)
            diagnostics.setLevel(logging.INFO)
            try:
                run_bridge(bound, dof_bridge, asset_directory, manifest)
            finally:
                diagnostics.removeHandler(handler)


def run_bridge(bound, bridge, asset_directory, manifest):
    class LocalHandler(bridge.DofHandler):
        def route(self):
            parts = urlsplit(self.path).path.strip("/").split("/")
            if parts[0] == "dlc":
                self.send_dlc(parts)
                return
            if parts[-1] not in LOCAL_ROUTES:
                # Keep the upstream behavior for extra DoF client routes.
                diagnostics.info("Unmapped game route")
            with bridge._save_lock:
                super().route()

        def _send(self, body_obj, log_note=""):
            if isinstance(body_obj, list):
                diagnostics.info("Game response types: %s", [
                    item.get("type") for item in body_obj if isinstance(item, dict)
                ])
            super()._send(body_obj, log_note)

        def send_dlc(self, parts):
            name = parts[-1]
            permitted = len(parts) == 2 and name not in {".", ".."} and "\\" not in name and (
                name in manifest or name in {"bundles.json", "Local"}
            )
            asset = asset_directory / name
            if not permitted or not asset.is_file():
                diagnostics.info("DLC missing: %s", name if permitted else "(unlisted)")
                self.send_error(404, "Asset unavailable in this installation")
                return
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
            parts = urlsplit(self.path).path.strip("/").split("/")
            route = parts[-1] if parts[-1] in LOCAL_ROUTES else "dlc" if parts[0] == "dlc" else "other"
            diagnostics.info("%s %s %s", self.command, route, code)

    with ThreadingHTTPServer(bound.getsockname(), LocalHandler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = bound
        server.server_name, server.server_port = bound.getsockname()
        diagnostics.info("Dawn of Fire 4.3.0 (%s); NPS %s:%s", BUILD, *bound.getsockname())
        server.serve_forever()
