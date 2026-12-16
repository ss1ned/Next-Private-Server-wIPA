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
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


MSM_BUNDLE_ID = "com.bigbluebubble.My-Singing-Monsters"
DOF_BUNDLE_ID = "com.bigbluebubble.msm2"
AUTH_KEYS = ("BBB_AUTH_SERVER", "BBB_AUTH2_SERVER")
PLIST_PATH = re.compile(r"Payload/[^/]+\.app/Info\.plist")
OFFLINE_ORIGIN = "http://127.0.0.1:18083/"
OFFLINE_FRAMEWORK = b"@rpath/NPSRuntime.framework/NPSRuntime\0"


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


def link_offline_framework(binary):
    _, _, _, _, count, size, _, _ = struct.unpack_from("<8I", binary)
    offset = 32
    sections = []
    has_framework_rpath = False
    for _ in range(count):
        command, length = struct.unpack_from("<II", binary, offset)
        if command == 0x19:  # LC_SEGMENT_64
            section_count = struct.unpack_from("<I", binary, offset + 64)[0]
            if 72 + section_count * 80 > length:
                raise ValueError("Invalid Mach-O segment sections.")
            for index in range(section_count):
                section_pos = offset + 72 + index * 80
                file_offset = struct.unpack_from("<I", binary, section_pos + 48)[0]
                if file_offset:
                    sections.append(file_offset)
        if command == 0x8000001C:  # LC_RPATH
            path_pos = struct.unpack_from("<I", binary, offset + 8)[0]
            path = binary[offset + path_pos:offset + length].split(b"\0", 1)[0]
            has_framework_rpath |= path == b"@executable_path/Frameworks"
        offset += length
    load_size = (24 + len(OFFLINE_FRAMEWORK) + 7) & ~7
    limit = offset + load_size
    if not has_framework_rpath or not sections or limit > min(sections) or any(binary[offset:limit]):
        raise ValueError("The executable has no compatible framework search path or header space.")
    load = struct.pack("<6I", 0xC, load_size, 24, 0, 0x10000, 0x10000)
    binary[offset:limit] = (load + OFFLINE_FRAMEWORK).ljust(load_size, b"\0")
    struct.pack_into("<II", binary, 16, count + 1, size + load_size)


def configure(source, output, endpoint, bundle_id, runtime=None, *, dof_auth_path=None):
    if source.resolve() == output.resolve() or output.exists():
        raise ValueError("Choose a new output path.")
    if not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", bundle_id):
        raise ValueError("Enter a valid test bundle identifier.")
    if bundle_id.lower() in (MSM_BUNDLE_ID.lower(), DOF_BUNDLE_ID):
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
        if dof_auth_path is not None:
            if info.get("CFBundleIdentifier") != DOF_BUNDLE_ID or info.get(
                "CFBundleShortVersionString"
            ) not in ("4.3.0", "4.3.2"):
                raise ValueError("Expected Dawn of Fire 4.3.0 or 4.3.2.")
        elif info.get("CFBundleIdentifier") != MSM_BUNDLE_ID or not all(
            isinstance(info.get(key), str) and info[key] for key in AUTH_KEYS
        ):
            raise ValueError("This IPA lacks the expected MSM server configuration.")
        executable = info.get("CFBundleExecutable")
        if not executable or PurePosixPath(executable).name != executable:
            raise ValueError("Invalid main executable name.")
        app = PurePosixPath(plist_name).parent
        executable_path = f"{app}/{executable}"
        verify_executable(original, executable_path)
        replacements = {}
        display_name = "DoF NPS" if dof_auth_path is not None else "MSM NPS"
        if dof_auth_path is not None:
            server_config = f"{app}/Data/Raw/server.txt"
            config = original.read(server_config).decode("utf-8")
            if [line.partition("=")[0] for line in config.splitlines()] != ["SERVER", "AUTH"]:
                raise ValueError("Unexpected Dawn of Fire server configuration.")
            replacements[server_config] = f"SERVER={endpoint}\nAUTH={endpoint}{dof_auth_path}\n".encode("utf-8")
            if runtime is not None:
                info["UIFileSharingEnabled"] = True
                info["LSSupportsOpeningDocumentsInPlace"] = True
        else:
            for key in AUTH_KEYS:
                info[key] = endpoint
        info["CFBundleIdentifier"] = bundle_id
        info["CFBundleDisplayName"] = display_name
        info["NSLocalNetworkUsageDescription"] = (
            "Connect to your Next Private Server on the local network."
        )
        if runtime is not None:
            if not (runtime / "Frameworks/NPSRuntime.framework/NPSRuntime").is_file():
                raise ValueError("Build the offline runtime payload first.")
            if not (runtime / "nps-runtime/server.py").is_file():
                raise ValueError("The offline server is missing from the payload.")
            info["CFBundleDisplayName"] = f"{display_name} Offline"
            binary = bytearray(original.read(executable_path))
            link_offline_framework(binary)
            replacements[executable_path] = binary
            additions = {
                f"{app}/{file.relative_to(runtime).as_posix()}": file
                for file in runtime.rglob("*")
                if file.is_file()
            }
            if additions.keys() & set(names):
                raise ValueError("Offline runtime file conflicts with the input IPA.")

        replacements[plist_name] = plistlib.dumps(info, fmt=plistlib.FMT_BINARY)

        with TemporaryDirectory(dir=output.parent, ignore_cleanup_errors=True) as staging:
            partial = Path(staging) / output.name
            with ZipFile(partial, "w") as patched:
                patched.comment = original.comment
                for item in original.infolist():
                    if item.filename in replacements:
                        patched.writestr(copy(item), replacements[item.filename])
                    else:
                        with original.open(item) as reader, patched.open(copy(item), "w") as writer:
                            shutil.copyfileobj(reader, writer, length=1024 * 1024)
                if runtime is not None:
                    for name, file in sorted(additions.items()):
                        entry = ZipInfo.from_file(file, name)
                        entry.create_system = 3
                        is_framework_binary = file.parent.suffix == ".framework" and file.name == file.parent.stem
                        entry.external_attr = (0o100755 if is_framework_binary else 0o100644) << 16
                        entry.compress_type = ZIP_DEFLATED
                        with file.open("rb") as reader, patched.open(entry, "w") as writer:
                            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            partial.rename(output)
    print(f"{display_name} {info['CFBundleShortVersionString']} configured for {endpoint}")
    print(f"{output} requires signing before installation.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--server", type=server_url)
    mode.add_argument("--offline-runtime", type=Path)
    parser.add_argument("--bundle-id")
    args = parser.parse_args()
    try:
        default_id = "com.ss1ned.nps.msm.offline" if args.offline_runtime else "com.ss1ned.nps.msm"
        configure(
            args.source, args.output, args.server or OFFLINE_ORIGIN,
            args.bundle_id or default_id, args.offline_runtime,
        )
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
