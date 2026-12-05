"""Set the NPS endpoint in a local, already unencrypted MSM iOS archive."""

import argparse
from copy import copy
from pathlib import Path, PurePosixPath
import plistlib
import re
import shutil
import struct
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZipFile


MSM_BUNDLE_ID = "com.bigbluebubble.My-Singing-Monsters"
AUTH_KEYS = ("BBB_AUTH_SERVER", "BBB_AUTH2_SERVER")
PLIST_PATH = re.compile(r"Payload/[^/]+\.app/Info\.plist")


def server_url(value):
    url = urlsplit(value)
    try:
        port = url.port
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.netloc.endswith(":")
        or (port is not None and port < 1)
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or any(char.isspace() or char == "\\" for char in value)
    ):
        raise argparse.ArgumentTypeError("Enter an HTTP or HTTPS server origin.")
    return f"{url.scheme}://{url.netloc}/"


def verify_executable(archive, name):
    with archive.open(name) as binary:
        header = binary.read(32)
        if len(header) != 32:
            raise ValueError("The main executable is missing a Mach-O header.")
        magic, cpu, _, file_type, count, size, _, _ = struct.unpack("<8I", header)
        if (magic, cpu, file_type) != (0xFEEDFACF, 0x100000C, 2):
            raise ValueError("Expected a thin ARM64 Mach-O executable.")
        if size > 1024 * 1024:
            raise ValueError("Unexpected Mach-O command size.")
        commands = binary.read(size)
    if len(commands) != size:
        raise ValueError("Truncated Mach-O commands.")
    offset = 0
    platform = None
    encryption = None
    for _ in range(count):
        if offset + 8 > size:
            raise ValueError("Invalid Mach-O commands.")
        command, length = struct.unpack_from("<II", commands, offset)
        if length < 8 or length % 8 or offset + length > size:
            raise ValueError("Invalid Mach-O command length.")
        if command == 0x32 and length >= 24:
            platform = struct.unpack_from("<I", commands, offset + 8)[0]
        if command == 0x2C and length >= 24:
            encryption = struct.unpack_from("<I", commands, offset + 16)[0]
        offset += length
    if offset != size or platform != 2 or encryption != 0:
        raise ValueError("Expected an already unencrypted iOS executable.")


def configure(source, output, endpoint, bundle_id):
    if source.resolve() == output.resolve() or output.exists():
        raise ValueError("Choose a new output path.")
    if not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", bundle_id):
        raise ValueError("Enter a valid test bundle identifier.")
    if bundle_id.lower() == MSM_BUNDLE_ID.lower():
        raise ValueError("Use a separate bundle identifier for the local test.")

    with ZipFile(source) as original:
        names = original.namelist()
        if len(set(names)) != len(names) or any(
            name.startswith("/") or "\\" in name or ".." in PurePosixPath(name).parts
            for name in names
        ):
            raise ValueError("Unsafe or duplicate IPA archive paths.")
        candidates = [name for name in names if PLIST_PATH.fullmatch(name)]
        if len(candidates) != 1:
            raise ValueError("Expected exactly one iOS application in Payload.")
        plist_name = candidates[0]
        info = plistlib.loads(original.read(plist_name))
        if info.get("CFBundleIdentifier") != MSM_BUNDLE_ID or not all(
            isinstance(info.get(key), str) and info[key] for key in AUTH_KEYS
        ):
            raise ValueError("This IPA lacks the expected MSM server configuration.")
        executable = info.get("CFBundleExecutable")
        if not executable or PurePosixPath(executable).name != executable:
            raise ValueError("Invalid main executable name.")
        verify_executable(original, f"{PurePosixPath(plist_name).parent}/{executable}")
        for key in AUTH_KEYS:
            info[key] = endpoint
        info["CFBundleIdentifier"] = bundle_id
        info["CFBundleDisplayName"] = "MSM NPS"
        info["NSLocalNetworkUsageDescription"] = (
            "Connect to your Next Private Server on the local network."
        )

        with TemporaryDirectory(dir=output.parent, ignore_cleanup_errors=True) as staging:
            partial = Path(staging) / output.name
            with ZipFile(partial, "w") as patched:
                patched.comment = original.comment
                for item in original.infolist():
                    if item.filename == plist_name:
                        patched.writestr(copy(item), plistlib.dumps(info, fmt=plistlib.FMT_BINARY))
                    else:
                        with original.open(item) as reader, patched.open(copy(item), "w") as writer:
                            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            partial.rename(output)
    print(f"MSM {info['CFBundleShortVersionString']} configured for {endpoint}")
    print(f"{output} requires signing before installation.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--server", type=server_url, required=True)
    parser.add_argument("--bundle-id", default="com.ss1ned.nps.msm")
    args = parser.parse_args()
    try:
        configure(args.source, args.output, args.server, args.bundle_id)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
