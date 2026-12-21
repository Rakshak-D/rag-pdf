"""Verify local evaluation builds, then publish only complete files to downloads."""
import argparse
import hashlib
from pathlib import Path
import stat
import tempfile

from release_manifest import manifest_bytes
from verify_distribution import verify


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "downloads"
PORTABLE = "Windows/RAG-PDF-Windows-x64.zip"
SETUP = "Windows/RAG-PDF-Windows-x64-Setup.exe"
ANDROID = {"arm64-v8a": "Android/RAG-PDF-arm64-debug.apk",
           "x86_64": "Android/RAG-PDF-x86_64-debug.apk"}
MANIFEST = OUTPUT / "SHA256SUMS.txt"


def checked(path):
    path = path.absolute()
    if not path.is_relative_to(ROOT) or ".." in path.parts:
        raise ValueError("Expected project path")
    for part in (path, *path.parents):
        if part == ROOT:
            break
        try:
            entry = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & 1024:
            raise ValueError("Linked build path")
    return path


def digest(path):
    return hashlib.sha256(checked(path).read_bytes()).hexdigest()


def write_file(path, payload):
    checked(path).parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(payload)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def stage(sources):
    # A source that failed verification never replaces a known working build.
    for name, path in sources.items():
        checked(path)
        if name == SETUP:
            with path.open("rb") as stream:
                if stream.read(2) != b"MZ":
                    raise ValueError("Missing Windows installer")
        else:
            verify(path, name)
    current = {}
    if checked(MANIFEST).exists():
        current = {line[66:]: line[:64] for line in MANIFEST.read_text(encoding="utf8").splitlines()}
    expected = {}
    for name in sorted((PORTABLE, SETUP, *ANDROID.values())):
        path = checked(OUTPUT / name)
        if name in sources:
            expected[name] = digest(sources[name])
        elif path.exists():
            if current.get(name) != digest(path):
                raise ValueError(f"Unverified existing download: {name}")
            expected[name] = current[name]
    for name, src in sources.items():
        path = OUTPUT / name
        write_file(path, src.read_bytes())
        if digest(path) != expected[name]:
            raise ValueError(f"Copy verification failed: {name}")
    write_file(MANIFEST, manifest_bytes(OUTPUT, [OUTPUT / name for name in expected], digest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portable", type=Path)
    parser.add_argument("--setup", type=Path)
    parser.add_argument("--apk", type=Path)
    parser.add_argument("--abi", choices=ANDROID)
    args = parser.parse_args()
    if bool(args.abi) != bool(args.apk) or (args.setup and not args.portable):
        parser.error("Supply --abi with --apk and --portable with --setup")
    sources = {}
    if args.portable:
        sources[PORTABLE] = args.portable
    if args.setup:
        sources[SETUP] = args.setup
    if args.apk:
        sources[ANDROID[args.abi]] = args.apk
    if not sources:
        parser.error("No build supplied")
    # Serialize two ABI builds updating the same manifest.
    import time
    lock = checked(OUTPUT / ".stage")
    OUTPUT.mkdir(exist_ok=True)
    for _ in range(120):
        try:
            lock.mkdir()
            break
        except FileExistsError:
            time.sleep(0.25)
    else:
        raise TimeoutError("Another download build is active or left downloads/.stage")
    try:
        stage(sources)
    finally:
        lock.rmdir()
    print(MANIFEST)


if __name__ == "__main__":
    main()
