"""Assemble a local Dawn of Fire 4.3.x NPS IPA from an unencrypted input."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from configure_game_ipa import OFFLINE_ORIGIN, PLIST_PATH, configure
from download_dlc import BUNDLE_NAME, local_manifest, unity_hashes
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
    for name in ("server.py", "progress.py"):
        shutil.copyfile(ROOT / "ios/dof" / name, resources / name)
    shutil.copyfile(ROOT / "LICENSE.md", resources / "NPS-LICENSE.md")
    auth_path = f"auth/api/{secrets.token_urlsafe(24)}/"
    (resources / "auth-path").write_text(auth_path, encoding="ascii")
    with ZipFile(launcher) as apk:
        for entry, relative in FIXTURES.items():
            with apk.open(entry) as source:
                copy_entry(resources / "defaults" / relative, source)
    return auth_path


def stage_dlc(ipa, directory, output):
    with ZipFile(ipa) as source:
        apps = [name for name in source.namelist() if PLIST_PATH.fullmatch(name)]
        if len(apps) != 1:
            raise ValueError("Expected exactly one iOS application in Payload.")
        dlc_path = "Data/Raw/DLC"
        root = apps[0].rsplit("/", 1)[0] + "/" + dlc_path + "/"
        manifest = json.loads(source.read(root + "bundles.json"))
        local = {name.removeprefix(root) for name in source.namelist() if name.startswith(root)}

    files = sorted(directory.iterdir())
    missing = set(manifest) - local
    staged = 0
    for bundle in files:
        if bundle.name not in missing:
            continue
        if not bundle.is_file() or not re.fullmatch(r"[a-zA-Z0-9_.-]+\.unity3d", bundle.name):
            raise ValueError(f"Invalid DLC filename: {bundle.name}")
        with bundle.open("rb") as content:
            if (bundle.stat().st_size != manifest[bundle.name]["size"]
                or content.read(8) != b"UnityFS\0"):
                raise ValueError(f"DLC does not match the IPA manifest: {bundle.name}")
            content.seek(0)
            copy_entry(output / dlc_path / bundle.name, content)
        staged += 1
    print(f"DLC: {staged} packages added; {len(missing) - staged} packages still absent.")


def stage_catalog(ipa, directory, output):
    resources = output / "nps-runtime" / "dlc-catalog"
    fallback = output / "Data/Raw/DLC"
    base_sizes, base_hashes, bundled = local_manifest(ipa)
    version = (directory / "version").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9]{1,8}", version) or int(version) == 0:
        raise ValueError("Invalid publisher DLC version.")
    index = (directory / "Server").read_bytes()
    hashes = unity_hashes(index)
    manifest = (directory / "bundles.json").read_bytes()
    sizes = json.loads(manifest)
    if sizes.keys() != hashes.keys() or not sizes:
        raise ValueError("DLC catalog names differ between Server and bundles.json.")

    updated = 0
    for name, spec in sizes.items():
        if not BUNDLE_NAME.fullmatch(name):
            raise ValueError(f"Invalid publisher DLC filename: {name}")
        if (base_hashes.get(name) == hashes[name] and base_sizes.get(name) == spec
            and (name in bundled or (fallback / name).is_file())):
            continue
        bundle = directory / name
        with bundle.open("rb") as content:
            if bundle.stat().st_size != spec["size"] or content.read(8) != b"UnityFS\0":
                raise ValueError(f"DLC file does not match publisher catalog {version}: {name}")
            content.seek(0)
            copy_entry(resources / name, content)
        updated += 1

    resources.mkdir(parents=True, exist_ok=True)
    (resources / "version").write_text(version, encoding="ascii")
    (resources / "Server").write_bytes(index)
    (resources / "bundles.json").write_bytes(manifest)
    print(f"DLC {version}: all {len(sizes)} packages staged, including {updated} catalog updates.")


def stage_progress_rules(source, output):
    import UnityPy

    with ZipFile(source) as ipa:
        plist = next(name for name in ipa.namelist() if PLIST_PATH.fullmatch(name))
        info = plistlib.loads(ipa.read(plist))
        version = info["CFBundleShortVersionString"]
        build = info["CFBundleVersion"].split(".")
        if len(build) != 5 or ".".join(build[:3]) != version or not build[3].isdigit():
            raise ValueError("Unexpected Dawn of Fire build number.")
        (output / "nps-runtime/client.json").write_text(
            json.dumps({"version": version, "build": int(build[3])}), encoding="ascii"
        )
        candidates = [name for name in ipa.namelist() if name.endswith("/Data/Raw/DLC/static_data.unity3d")]
        if len(candidates) != 1:
            raise ValueError("Expected the Dawn of Fire static data bundle.")
        updated = output / "nps-runtime/dlc-catalog/static_data.unity3d"
        bundle = updated.read_bytes() if updated.is_file() else ipa.read(candidates[0])
    assets = UnityPy.load(bundle)
    classes = {
        entry.path_id: entry.parse_as_dict()["m_ClassName"]
        for entry in assets.objects if entry.type.name == "MonoScript"
    }
    items = []
    recipes = {}
    structures = {}
    for entry in assets.objects:
        if entry.type.name != "MonoBehaviour":
            continue
        item = entry.parse_as_dict()
        script = item.get("m_Script", {}).get("m_PathID")
        kind = classes.get(script, "")
        if kind == "RecipeStatic":
            for reward in item.get("rewards", []):
                if reward["entity"]["id"] == 547 and reward["count"] > 0:
                    recipes[item["databaseId"]] = reward["count"]
        elif kind.startswith("Structure"):
            book = [row["id"] for row in item.get("recipeBook", {}).get("recipes", [])]
            structures[item["databaseId"]] = (book, item.get("upgradeRecipe", {}).get("id", 0))
        if (classes.get(script) == "EntityStatic" and item.get("inventoryVisible")
            and item.get("includeInOrders") and not item.get("isLocked")):
            items.append({"id": item["databaseId"], "level": item["level"]})
    upgrades = {}
    for database, (book, repeatable) in structures.items():
        targets = {recipe: recipes[recipe] for recipe in book if recipe in recipes}
        if repeatable:
            targets[repeatable] = 0
        upgrades[database] = targets
    upgrades = {key: value for key, value in upgrades.items() if value}
    if not items or not upgrades:
        raise ValueError("DLC static data lacks Monster Wants items or building upgrade recipes.")
    items.sort(key=lambda item: item["id"])
    defaults = output / "nps-runtime/defaults"
    (defaults / "order-items.json").write_text(json.dumps(items), encoding="utf-8")
    (defaults / "structure-upgrades.json").write_text(json.dumps(upgrades), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--python", required=True, type=Path)
    parser.add_argument("--launcher", required=True, type=Path)
    parser.add_argument("--native", required=True, type=Path)
    parser.add_argument("--dlc-dir", type=Path, help="Directory of compatible iOS Unity bundles.")
    parser.add_argument("--catalog", type=Path, help="Complete publisher DLC overlay and manifests.")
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
            if args.dlc_dir is not None:
                stage_dlc(args.source, args.dlc_dir, payload)
            if args.catalog is not None:
                stage_catalog(args.source, args.catalog, payload)
            stage_progress_rules(args.source, payload)
            configure(args.source, args.output, OFFLINE_ORIGIN, "com.ss1ned.nps.dof",
                      payload, dof_auth_path=auth_path)
    except (ImportError, KeyError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
