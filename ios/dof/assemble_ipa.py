"""Assemble a local Dawn of Fire 4.3.0 NPS IPA from an unencrypted input."""

import argparse
from hashlib import sha256
from pathlib import Path
import secrets
import shutil
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from configure_game_ipa import OFFLINE_ORIGIN, configure
from offline.assemble_runtime import ROOT, copy_entry, stage_native, stage_python


# Standalone native runtime used by the original MSM offline test, before it
# gained MSM-specific native login initialization.
RUNTIME_SHA256 = "5856938c3f44b7fc1ce09f8c62f75049b2edc8113fe29e320a7350bdb160bd72"

FIXTURES = {
    "assets/dof_known_responses/msm2auth_10.json": "known_responses/msm2auth_10.json",
    "assets/dof_known_responses/starter_island.json": "known_responses/starter_island.json",
    "assets/dof_entity_catalog.json": "dof_entity_catalog.json",
}


def stage_dof(launcher, output):
    resources = output / "nps-runtime"
    (resources / "nps").mkdir()
    shutil.copyfile(ROOT / "py/dof_bridge.py", resources / "nps/dof_bridge.py")
    shutil.copyfile(ROOT / "ios/dof/server.py", resources / "server.py")
    shutil.copyfile(ROOT / "LICENSE.md", resources / "NPS-LICENSE.md")
    auth_path = f"auth/api/{secrets.token_urlsafe(24)}/"
    (resources / "auth-path").write_text(auth_path, encoding="ascii")
    with ZipFile(launcher) as apk:
        for entry, relative in FIXTURES.items():
            with apk.open(entry) as source:
                copy_entry(resources / "defaults" / relative, source)
    return auth_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--python", required=True, type=Path)
    parser.add_argument("--launcher", required=True, type=Path)
    parser.add_argument("--native", required=True, type=Path)
    args = parser.parse_args()
    try:
        with ZipFile(args.native) as native:
            digest = sha256(native.read("NPSRuntime.framework/NPSRuntime")).hexdigest()
        if digest != RUNTIME_SHA256:
            raise ValueError("Use the standalone runtime with the three-argument serve ABI.")
        with TemporaryDirectory(dir=args.output.parent, ignore_cleanup_errors=True) as temp:
            payload = Path(temp)
            stage_python(args.python, payload)
            stage_native(args.native, payload)
            auth_path = stage_dof(args.launcher, payload)
            configure(args.source, args.output, OFFLINE_ORIGIN, "com.ss1ned.nps.dof",
                      payload, dof_auth_path=auth_path)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
