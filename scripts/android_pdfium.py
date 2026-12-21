"""Pin the Android PDFium binaries independently of the PdfiumAndroid JNI wrapper."""
import argparse
import hashlib
import io
import json
import tarfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

BRANCH = "8218"
BASE = f"https://github.com/bblanchon/pdfium-binaries/releases/download/chromium%2F{BRANCH}/"
ARCHIVES = {
    "arm64-v8a": ("arm64", "a6c7d074a41e049d61b6ca748fa87baed9da92db2e70f66e84cfd371db425aa3"),
    "x86_64": ("x64", "938d8a941e280c494900a64c81e9b3bb184a71774c02db9973d0040ac38c03b2"),
}
LIBRARIES = {
    "arm64-v8a": "42c0c8a165aa161ced8e867f2c3c61a3280c311fee64afee546f90deb4ad353d",
    "x86_64": "540b3a1f633766efb8ca2a59b5e842101ea6c9a7b319f07b3b99a7440fd9a020",
}
PREFIX = f"assets/notices/pdfium-{BRANCH}/"
NOTICES = "a8fff05c9c2f23352fed84e9c045e62f9c9a77ce53006982c91a356e1b8ddebd"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_notices(files):
    inventory = {name: digest(data) for name, data in files.items()}
    if digest(json.dumps(inventory, sort_keys=True).encode()) != NOTICES:
        raise ValueError("PDFium license inventory differs from the pinned release")


def verify_pdfium(apk, abis):
    for abi in abis:
        if digest(apk.read(f"lib/{abi}/libpdfium.so")) != LIBRARIES[abi]:
            raise ValueError(f"Unexpected PDFium library for {abi}")
    check_notices({n: apk.read(n) for n in apk.namelist() if n.startswith(PREFIX)})


def stage(output, offline):
    for abi, (cpu, expected) in ARCHIVES.items():
        name = f"pdfium-android-{cpu}.tgz"
        cached = output.parent / "pdfium-archives" / name
        if cached.is_file():
            blob = cached.read_bytes()
        elif offline:
            raise FileNotFoundError(f"Offline build requires {cached}")
        else:
            with urlopen(BASE + name, timeout=90) as response:
                blob = response.read(16 * 1024 * 1024)
        if digest(blob) != expected:
            raise ValueError(f"Invalid PDFium archive {name}")
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            library = tar.extractfile("lib/libpdfium.so").read()
            notices = {PREFIX + m.name: tar.extractfile(m).read() for m in tar
                       if m.isfile() and (m.name == "LICENSE" or m.name.startswith("licenses/"))}
        check_notices(notices)
        if digest(library) != LIBRARIES[abi]:
            raise ValueError(f"Invalid PDFium binary for {abi}")
        if not cached.exists():
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(blob)
        files = {f"jni/{abi}/libpdfium.so": library, **notices}
        for path, data in files.items():
            target = output / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists() or target.read_bytes() != data:
                target.write_bytes(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        with ZipFile(args.path) as apk:
            abis = {n.split("/")[1] for n in apk.namelist() if n.endswith("/libpdfium.so")}
            if not abis or not abis <= LIBRARIES.keys():
                raise ValueError("Missing or unknown PDFium ABI")
            verify_pdfium(apk, abis)
    else:
        stage(args.path, args.offline)


if __name__ == "__main__":
    main()
