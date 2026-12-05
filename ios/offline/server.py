"""Start the NPS bridge on the loopback socket created by its iOS framework."""

import json
import logging
import os
from pathlib import Path
import shutil
import socket
import sys


ACCOUNT = "NPSiOSLocal"
TEST_EMAIL = "nps-ios@example.com"
LOCAL_PASSWORD = "OfflineNps100"


def seed_json(path, value):
    if path.exists():
        return
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(value), encoding="utf-8")
    pending.replace(path)


def prepare(base, defaults, port):
    extension = base / "SFS2X" / "extensions" / "MSM"
    players = extension / "players"
    players.mkdir(parents=True, exist_ok=True)
    save_path = players / f"{ACCOUNT}.json"
    if not save_path.exists():
        starter = json.loads((defaults / "MaxedDefault.json").read_text(encoding="utf-8"))
        starter["player_object"]["display_name"] = "NPS iOS"
        seed_json(save_path, starter)
    player_id = json.loads(save_path.read_text(encoding="utf-8"))["player_object"]["user_id"]
    seed_json(base / "Accounts.json", [{
        "username": ACCOUNT,
        "email": TEST_EMAIL,
        "password": LOCAL_PASSWORD,
        "user_id": str(player_id),
        "user_game_id": ACCOUNT,
    }])

    db = extension / "db_files"
    db.mkdir(exist_ok=True)
    for table in (defaults / "db_files").glob("*.json"):
        destination = db / table.name
        if not destination.is_file():
            pending = destination.with_suffix(".tmp")
            shutil.copyfile(table, pending)
            pending.replace(destination)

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


def serve(fd, directory, resources):
    base = Path(directory)
    defaults = Path(resources) / "defaults"
    with socket.socket(fileno=fd) as listener:
        host, port = listener.getsockname()
        if host != "127.0.0.1":
            raise ValueError("The embedded server requires an IPv4 loopback listener.")
        prepare(base, defaults, port)
        os.environ["NPS_BASE_DIR"] = str(base)
        sys.path.insert(0, str(Path(resources) / "nps"))
        import bridge_core
        from uvicorn import Config, Server

        bridge_core.logger.addFilter(RequestMetadataOnly())
        bridge_core.set_active_username(ACCOUNT)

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
