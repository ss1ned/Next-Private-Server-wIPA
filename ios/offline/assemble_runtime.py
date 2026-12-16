"""Stage the compiled iOS runtime and NPS data for local IPA assembly."""

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import plistlib
import shutil
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
PYTHON_SHA256 = "d06acf2a9c7964a8689566353a0e707402eff822037de5e29ba0e16040f7047d"
PYTHON_LIB = "nps-runtime/python/lib/"


def copy_entry(target, content, mode=0o644):
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as out:
        shutil.copyfileobj(content, out)
    target.chmod(mode)


def archive_path(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name:
        raise ValueError(f"Unsafe archive path: {name}")
    return path


def stage_python(archive, output):
    with archive.open("rb") as supplied:
        if hashlib.file_digest(supplied, "sha256").hexdigest() != PYTHON_SHA256:
            raise ValueError("Python iOS support archive checksum mismatch.")
    prefixes = {
        "Python.xcframework/lib/": PYTHON_LIB,
        "Python.xcframework/ios-arm64/lib-arm64/": PYTHON_LIB,
        "Python.xcframework/ios-arm64/Python.framework/": "Frameworks/Python.framework/",
    }
    with tarfile.open(archive, "r:gz") as distribution:
        manifest = plistlib.load(distribution.extractfile(
            "Python.xcframework/build/iOS-dylib-Info-template.plist"
        ))
        for item in distribution:
            if not item.isfile() or item.name.endswith(".dylib"):
                continue
            for prefix, dest in prefixes.items():
                if item.name.startswith(prefix):
                    name = archive_path(item.name.removeprefix(prefix))
                    with distribution.extractfile(item) as content:
                        copy_entry(output / dest / name, content, item.mode)
                    break

    stdlib = output / PYTHON_LIB / "python3.13"
    if not (stdlib / "encodings" / "__init__.py").is_file():
        raise ValueError("Python standard library is missing.")
    for module in sorted((stdlib / "lib-dynload").glob("*.so")):
        name = module.name.split(".", 1)[0]
        binary = output / "Frameworks" / f"{name}.framework" / name
        binary.parent.mkdir(parents=True)
        module.rename(binary)
        info = dict(
            manifest, CFBundleName=name, CFBundleExecutable=name,
            CFBundleIdentifier=f"com.ss1ned.nps.python.{name.replace('_', '-')}",
        )
        (binary.parent / "Info.plist").write_bytes(plistlib.dumps(info))
        reference = module.with_suffix(".fwork")
        reference.write_text(binary.relative_to(output).as_posix() + "\n", encoding="utf-8")
        binary.with_suffix(".origin").write_text(
            reference.relative_to(output).as_posix() + "\n", encoding="utf-8"
        )


def stage_packages(wheels, output):
    packages = output / "nps-runtime" / "packages"
    requirements = (ROOT / "ios/offline/requirements.txt").read_text(encoding="utf-8").splitlines()
    for requirement in requirements:
        name, version = requirement.split("==", 1)
        prefix = name.replace("-", "_") + f"-{version}-"
        chosen = [file for file in wheels.glob("*.whl") if file.name.lower().startswith(prefix)]
        if len(chosen) != 1 or not chosen[0].name.endswith("-none-any.whl"):
            raise ValueError(f"Expected one platform-independent wheel for {requirement}.")
        with ZipFile(chosen[0]) as wheel:
            for entry in wheel.infolist():
                if entry.is_dir():
                    continue
                path = archive_path(entry.filename)
                if path.parts[0].endswith(".data"):
                    continue
                with wheel.open(entry) as content:
                    copy_entry(packages / path, content)
    # NPS uses Config and Server directly. Loading Uvicorn's CLI also imports
    # multiprocessing, which is unavailable on iOS.
    initializer = packages / "uvicorn" / "__init__.py"
    code = initializer.read_text(encoding="utf-8")
    source = "from uvicorn.main import Server, main, run"
    if source not in code:
        raise ValueError("Unexpected Uvicorn initializer.")
    code = code.replace(source, "from uvicorn.server import Server")
    initializer.write_text(
        code.replace('["main", "run", "Config", "Server"]', '["Config", "Server"]'),
        encoding="utf-8",
    )


def stage_nps(launcher, output):
    app = output / "nps-runtime"
    nps = app / "nps"
    nps.mkdir(parents=True)
    for source in (ROOT / "py").glob("*.py"):
        shutil.copyfile(source, nps / source.name)
    shutil.copyfile(ROOT / "ios/offline/server.py", app / "server.py")
    shutil.copyfile(ROOT / "LICENSE.md", app / "NPS-LICENSE.md")
    defaults = app / "defaults"
    db = defaults / "db_files"
    db.mkdir(parents=True)
    revision = hashlib.sha256()
    for table in sorted((ROOT / "data").glob("*.json")):
        revision.update(table.name.encode())
        revision.update(hashlib.sha256(table.read_bytes()).digest())
        shutil.copyfile(table, db / table.name)
    (defaults / "db-revision").write_text(revision.hexdigest(), encoding="ascii")
    with ZipFile(launcher) as apk:
        with apk.open("assets/Data/players/MaxedDefault.json") as source:
            copy_entry(defaults / "MaxedDefault.json", source)


def stage_native(native, output):
    frame = output / "Frameworks" / "NPSRuntime.framework"
    with ZipFile(native) as binary:
        for name in ("NPSRuntime", "Info.plist"):
            with binary.open(f"NPSRuntime.framework/{name}") as content:
                copy_entry(frame / name, content, 0o755 if name == "NPSRuntime" else 0o644)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", required=True, type=Path)
    parser.add_argument("--native", required=True, type=Path)
    parser.add_argument("--wheels", required=True, type=Path)
    parser.add_argument("--launcher", required=True, type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new runtime staging directory.")
    with TemporaryDirectory(dir=args.output.parent, ignore_cleanup_errors=True) as temp:
        staged = Path(temp) / "payload"
        stage_python(args.python, staged)
        stage_packages(args.wheels, staged)
        stage_nps(args.launcher, staged)
        stage_native(args.native, staged)
        staged.rename(args.output)


if __name__ == "__main__":
    main()
