"""Start the NPS bridge on the loopback socket created by its iOS framework."""

import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys


ACCOUNT = "NPSiOSLocal"
TEST_EMAIL = "nps-ios@example.com"


def seed_json(path, value):
    if path.exists():
        return
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(value), encoding="utf-8")
    pending.replace(path)


def prepare(base, defaults, port, password=None):
    extension = base / "SFS2X" / "extensions" / "MSM"
    players = extension / "players"
    players.mkdir(parents=True, exist_ok=True)
    save_path = players / f"{ACCOUNT}.json"
    if not save_path.exists():
        starter = json.loads((defaults / "MaxedDefault.json").read_text(encoding="utf-8"))
        starter["player_object"]["display_name"] = "NPS iOS"
        seed_json(save_path, starter)
    accounts = base / "Accounts.json"
    if not accounts.is_file():
        player_id = json.loads(save_path.read_text(encoding="utf-8"))["player_object"]["user_id"]
        seed_json(accounts, [{
            "username": ACCOUNT,
            "email": TEST_EMAIL,
            "password": password or secrets.token_urlsafe(18),
            "user_id": str(player_id),
            "user_game_id": ACCOUNT,
        }])

    db = extension / "db_files"
    db.mkdir(exist_ok=True)
    marker = extension / "db-revision"
    revision = (defaults / "db-revision").read_bytes()
    refresh = not marker.is_file() or marker.read_bytes() != revision
    for table in (defaults / "db_files").glob("*.json"):
        destination = db / table.name
        if refresh or not destination.is_file():
            pending = destination.with_suffix(".tmp")
            shutil.copyfile(table, pending)
            pending.replace(destination)
    if refresh:
        # Commit the revision last so interrupted upgrades retry on next launch.
        pending = marker.with_suffix(".tmp")
        pending.write_bytes(revision)
        pending.replace(marker)

    seed_json(base / "Config.json", {
        "host": "127.0.0.1",
        "server_ip": "127.0.0.1",
        "http_ports": [port],
    })


class RequestMetadataOnly(logging.Filter):
    def filter(self, record):
        message = str(record.msg)
        return not (
            message.startswith(("existing_accounts ", "waf ", "catch_all "))
            or message.endswith("query=%r")
        )


def install_local_login(bridge):
    from fastapi import Request
    from fastapi.responses import JSONResponse

    def local_account():
        return next(account for account in bridge.load_accounts() if account["username"] == ACCOUNT)

    def matches(account, username, password):
        return username == ACCOUNT and secrets.compare_digest(
            str(account["password"]).encode(), str(password or "").encode()
        )

    def reply(payload):
        return JSONResponse(
            payload, headers={"authorization": f"Bearer {payload['access_token']}"}
        )

    async def game_config():
        result = bridge.game_config_response_exact()
        result["config"].update(type="ios", login_types=[{
            "type": "anon",
            "auto_create": True,
            "can_bind_to": False,
            "can_create": True,
        }])
        return result

    async def find_account():
        return {"ok": True, "accounts": []}

    async def existing_accounts(request: Request):
        params = await bridge.params(request)
        try:
            logins = json.loads(params.get("l") or "[]")
        except (TypeError, ValueError):
            logins = []
        account = local_account()
        found = isinstance(logins, list) and any(
            isinstance(login, dict)
            and login.get("t") == "anon"
            and matches(account, login.get("u"), login.get("p"))
            for login in logins
        )
        return {"ok": True, "accounts": [{"u": ACCOUNT, "t": "anon"}] if found else []}

    async def register_local_account():
        account = local_account()
        return reply(bridge.email_account_response_exact(
            ACCOUNT, account["password"], account["user_id"], account["user_game_id"],
            login_type="anon",
        ))

    async def token(request: Request):
        params = await bridge.params(request)
        if params.get("t") != "anon":
            return await bridge.auth_handler(request)
        account = local_account()
        if not matches(account, params.get("u"), params.get("p")):
            return bridge.error(bridge.AuthCode.BAD_CREDENTIALS)
        return reply(bridge.token_response_exact(account, login_type="anon"))

    # Place the offline handlers ahead of the standard bridge routes.
    app = bridge.app
    old_route_count = len(app.router.routes)
    for path, handler in (
        ("game_config", game_config), ("find_account", find_account),
        ("existing_accounts", existing_accounts), ("anon_account", register_local_account),
        ("token", token),
    ):
        for suffix in ("", "/"):
            app.add_api_route(f"/auth/api/{path}{suffix}", handler, methods=["GET", "POST"])
    app.router.routes[:] = app.router.routes[old_route_count:] + app.router.routes[:old_route_count]


def serve(fd, directory, resources, password=None):
    base = Path(directory)
    defaults = Path(resources) / "defaults"
    with socket.socket(fileno=fd) as listener:
        host, port = listener.getsockname()
        if host != "127.0.0.1":
            raise ValueError("The embedded server requires an IPv4 loopback listener.")
        prepare(base, defaults, port, password)
        os.environ["NPS_BASE_DIR"] = str(base)
        sys.path.insert(0, str(Path(resources) / "nps"))
        import bridge_core
        import msm_repair
        from uvicorn import Config, Server

        bridge_core.logger.addFilter(RequestMetadataOnly())
        result = json.loads(msm_repair.repair_file(
            bridge_core.SFS_PLAYERS_DIR / f"{ACCOUNT}.json", bridge_core.SFS_DB_DIR, base
        ))
        if not result["ok"]:
            bridge_core.logger.warning("Automatic save repair could not run")
        bridge_core.set_active_username(ACCOUNT)
        install_local_login(bridge_core)

        config = Config(
            bridge_core.bridge_watch.observe_http(bridge_core.app),
            host=host,
            port=port,
            http="h11",
            ws=bridge_core.BridgeWebSocketProtocol,
            ws_ping_timeout=90,
            access_log=False,
            proxy_headers=False,
            lifespan="on",
        )
        Server(config).run(sockets=[listener])
