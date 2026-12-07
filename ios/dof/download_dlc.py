"""Fetch missing iOS DLC whose Unity hashes match the supplied Dawn of Fire IPA."""

import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote
from urllib.request import urlopen
from zipfile import ZipFile


CATALOG_URL = re.compile(
    r"(https://dlc2\.bbbgame\.net/monster_babies/dlc/[0-9]{8}-[0-9a-f]{12}/ios)"
    r"(?:/[^/?#]+)?/?"
)
BUNDLE_NAME = re.compile(r"[a-zA-Z0-9_.-]+\.unity3d")


def unity_hashes(content):
    try:
        import UnityPy
    except ImportError as error:
        raise ValueError("Install UnityPy to compare Unity DLC manifests.") from error
    for item in UnityPy.load(content).objects:
        if item.type.name != "AssetBundleManifest":
            continue
        metadata = item.parse_as_dict()
        names = dict(metadata["AssetBundleNames"])
        return {
            names[index]: bytes(entry["AssetBundleHash"][f"bytes[{i}]"] for i in range(16))
            for index, entry in metadata["AssetBundleInfos"]
        }
    raise ValueError("The DLC catalog has no Unity AssetBundleManifest.")


def fetch(url, limit):
    with urlopen(url, timeout=30) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError("Unexpected size for a DLC response.")
    return body


def local_manifest(ipa):
    with ZipFile(ipa) as archive:
        paths = [name for name in archive.namelist() if re.fullmatch(
            r"Payload/[^/]+\.app/Data/Raw/DLC/Local", name
        )]
        if len(paths) != 1:
            raise ValueError("Expected one bundled iOS Unity DLC manifest.")
        prefix = paths[0].removesuffix("Local")
        bundled = {name.removeprefix(prefix) for name in archive.namelist() if name.startswith(prefix)}
        sizes = json.loads(archive.read(prefix + "bundles.json"))
        hashes = unity_hashes(archive.read(paths[0]))
    return sizes, hashes, bundled


def download(source, directory, base_url):
    sizes, hashes, bundled = local_manifest(source)
    pending = sorted(set(sizes) - bundled - {file.name for file in directory.iterdir() if file.is_file()})
    if not pending:
        return []

    remote_sizes = json.loads(fetch(base_url + "bundles.json", 2 * 1024 * 1024))
    remote_hashes = unity_hashes(fetch(base_url + "Server", 2 * 1024 * 1024))
    unavailable = []
    for name in pending:
        expected = sizes[name]["size"]
        if (not BUNDLE_NAME.fullmatch(name) or hashes.get(name) is None
            or hashes[name] != remote_hashes.get(name)
            or remote_sizes.get(name, {}).get("size") != expected):
            unavailable.append(name)
            continue
        body = fetch(base_url + quote(name, safe=""), expected)
        if len(body) != expected or not body.startswith(b"UnityFS\0"):
            raise ValueError(f"The response was not the expected Unity bundle: {name}")
        with TemporaryDirectory(dir=directory) as temp:
            temporary = Path(temp) / name
            temporary.write_bytes(body)
            temporary.replace(directory / name)
        print(f"Verified and downloaded {name}")
    return unavailable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ipa", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("catalog", help="Public iOS catalog URL from the publisher's game log.")
    args = parser.parse_args()
    catalog = CATALOG_URL.fullmatch(args.catalog)
    if catalog is None:
        parser.error("Use a public iOS DLC catalog on dlc2.bbbgame.net.")
    try:
        args.directory.mkdir(parents=True, exist_ok=True)
        unavailable = download(args.ipa, args.directory, catalog[1] + "/")
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    if unavailable:
        parser.exit(1, "No matching publisher files for:\n" + "\n".join(unavailable) + "\n")
    print("All DLC packages are available.")


if __name__ == "__main__":
    main()
