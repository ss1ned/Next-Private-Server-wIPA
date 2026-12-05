"""Run the real NPS bridge with a separate starter save for a LAN client test."""

import argparse
from ipaddress import IPv4Address, IPv4Network
import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import sys
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = "NPSiOSLocal"
STARTER_PATH = "assets/Data/players/Starter.json"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def prepare(base, launcher, host, port):
    marker = base / ".nps-ios-lan"
    if not marker.is_file() and base.exists() and any(base.iterdir()):
        raise ValueError("Use a dedicated, empty directory for the LAN test.")
    players = base / "SFS2X" / "extensions" / "MSM" / "players"
    db = players.parent / "db_files"
    players.mkdir(parents=True, exist_ok=True)
    db.mkdir(exist_ok=True)
    save = players / f"{ACCOUNT}.json"
    if not save.exists():
        with ZipFile(launcher) as apk:
            starter = json.loads(apk.read(STARTER_PATH))
        player = starter["player_object"]
        if player.get("level") != 1 or not player.get("islands"):
            raise ValueError("The launcher has no usable level-one starter save.")
        player["display_name"] = "NPS iOS"
        write_json(save, starter)
    for table in (ROOT / "data").glob("*.json"):
        target = db / table.name
        if not target.exists():
            shutil.copyfile(table, target)
    accounts = base / "Accounts.json"
    if not accounts.exists():
        player_id = json.loads(save.read_text(encoding="utf-8"))["player_object"]["user_id"]
        write_json(accounts, [{
            "username": ACCOUNT,
            "email": "nps-ios@example.invalid",
            "password": secrets.token_urlsafe(18),
            "user_id": str(player_id),
            "user_game_id": ACCOUNT,
        }])
    config = base / "Config.json"
    settings = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    settings.update(host=str(host), server_ip=str(host), http_ports=[port])
    write_json(config, settings)
    marker.touch()


class OmitRequestContents(logging.Filter):
    def filter(self, record):
        message = str(record.msg)
        return not (
            message.startswith(("existing_accounts ", "waf ", "catch_all "))
            or message.endswith("query=%r")
        )


def run(base, host, port, network):
    os.environ["NPS_BASE_DIR"] = str(base)
    sys.path.insert(0, str(ROOT / "py"))
    import bridge_core
    from starlette.responses import PlainTextResponse
    import uvicorn

    bridge_core.logger.addFilter(OmitRequestContents())
    bridge_core.set_active_username(ACCOUNT)
    application = bridge_core.bridge_watch.observe_http(bridge_core.app)

    async def lan_only(scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            await application(scope, receive, send)
            return
        client = scope.get("client")
        if client is None or IPv4Address(client[0]) not in network:
            if kind == "http":
                await PlainTextResponse("Not found", status_code=404)(scope, receive, send)
            else:
                await send({"type": "websocket.close", "code": 1008})
            return
        path = ascii(scope["path"][:160])
        if kind == "http":
            async def log_response(message):
                if message["type"] == "http.response.start":
                    print(f"{client[0]} {scope['method']} {path} {message['status']}", flush=True)
                await send(message)

            await application(scope, receive, log_response)
        else:
            print(f"{client[0]} WebSocket {path}", flush=True)
            await application(scope, receive, send)

    uvicorn.run(
        lan_only,
        host=str(host),
        port=port,
        ws=bridge_core.BridgeWebSocketProtocol,
        ws_ping_timeout=90,
        access_log=False,
        proxy_headers=False,
        lifespan="on",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", required=True, type=Path, help="Local NPS 15.2 APK")
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--host", required=True, type=IPv4Address)
    parser.add_argument("--network", required=True, type=IPv4Network)
    parser.add_argument("--port", type=int, default=18083)
    args = parser.parse_args()
    lan_ranges = tuple(IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
    if not any(args.network.subnet_of(lan) for lan in lan_ranges) or args.host not in args.network:
        parser.error("Use a private LAN address and subnet.")
    if not 1 <= args.port <= 65535:
        parser.error("Use a valid port.")
    prepare(args.data_dir.resolve(), args.launcher, args.host, args.port)
    run(args.data_dir.resolve(), args.host, args.port, args.network)


if __name__ == "__main__":
    main()
