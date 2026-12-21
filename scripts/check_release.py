"""Fail closed on mixed candidates, substituted archives and incomplete manifests."""
import argparse
import base64
import json
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

if __package__:
    from .native_provenance import mupdf_notices, native_inventory
else:
    from native_provenance import mupdf_notices, native_inventory

from release_manifest import manifest_bytes
from source_bundle import ROOT, SOURCES, git
from verify_distribution import require, verify


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def windows(portable, setup):
    verify(portable)
    data = setup.read_bytes()
    require(data[:2] == b"MZ" and len(data) > 1_000_000, "Invalid installer")
    offset = int.from_bytes(data[60:64], "little")
    require(data[offset:offset + 4] == b"PE\0\0", "Missing PE header")
    marker = "RAG-PDF sha256=" + base64.b64encode(bytes.fromhex(digest(portable))).decode()
    require(marker.encode("utf-16le") in data, "Installer belongs to another payload")
    require("1.1.0.0".encode("utf-16le") in data, "Installer version")
    with ZipFile(portable) as z:
        host = z.read("RAG-PDF.exe")
        require(host[:2] == b"MZ" and "1.1.0.0".encode("utf-16le") in host, "Host version")
        for file in (ROOT / "backend/product").glob("*.py"):
            require(z.read("backend/product/" + file.name).splitlines() == file.read_bytes().splitlines(),
                    "Backend differs from checkout")


def android(apk, tools, variant, fingerprint):
    verify(apk)
    suffix = ".exe" if (tools / "aapt.exe").exists() else ""
    metadata = subprocess.check_output([tools / ("aapt" + suffix), "dump", "badging", apk]).decode("utf8")
    app = "app.ragpdf" + (".debug" if variant == "debug" else "")
    require(f"package: name='{app}' versionCode='12' versionName='1.1.0'" in metadata, "Wrong Android package")
    require("sdkVersion:'34'" in metadata, "Android minimum version")
    abi = "arm64-v8a" if "arm64" in apk.name else "x86_64"
    require(f"native-code: '{abi}'" in metadata.splitlines(), "APK architecture")
    subprocess.run([tools / ("zipalign" + suffix), "-c", "-P", "16", "4", apk], check=True)
    if variant != "unsigned":
        signer = tools / ("apksigner.bat" if suffix else "apksigner")
        result = subprocess.check_output([signer, "verify", "--print-certs", apk]).decode()
        fingerprints = [line.split(": ")[-1] for line in result.splitlines() if "certificate SHA-256 digest:" in line]
        require(len(fingerprints) == 1 and fingerprints[0] == fingerprint, "Unexpected Android signer")


def documents(source, notices, binaries):
    with ZipFile(source) as src, ZipFile(notices) as legal:
        for z in (src, legal):
            require(z.testzip() is None and len(z.namelist()) == len(set(z.namelist())), "Archive integrity")
        meta = json.loads(src.read("BUILD.json"))
        revision = git("rev-parse", "HEAD").decode().strip()
        require(meta["commit"] == revision, "Stale source revision")
        require(meta["binaries_sha256"] == {p.name: digest(p) for p in binaries}, "Mixed binary versions")
        require(meta["upstream"] == {k: list(v) for k, v in SOURCES.items()}, "Upstream metadata")
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "tree.zip"
            git("archive", "--format=zip", "--prefix=rag-pdf/", "-o", str(snapshot), revision)
            with ZipFile(snapshot) as tree:
                expected = set(tree.namelist()) | {"BUILD.json"} | {"upstream/" + name for name in SOURCES}
                require(set(src.namelist()) == expected, "Source file list")
                for name in tree.namelist():
                    require(src.read(name) == tree.read(name), "Source mismatch " + name)
        for name, (_, expected) in SOURCES.items():
            require(sha256(src.read("upstream/" + name)).hexdigest() == expected, "Wrong upstream source")
        legal_files = mupdf_notices(src)
        for file in ("LICENSE", "LICENSE-MIT.txt", "docs/operations/redistribution.md"):
            legal_files[Path(file).name] = git("show", revision + ":" + file)
        with ZipFile(binaries[2]) as portable:
            inventory = json.loads(portable.read("notices/inventory.json"))
            require(len(inventory) >= 30 and all(item["notices_sha256"] for item in inventory.values()),
                    "Incomplete inventory")
            paths = {p for item in inventory.values() for p in item["notices_sha256"]}
            for name in paths | {"frontend/dist/THIRD-PARTY.txt", "notices/inventory.json"}:
                legal_files["windows/" + name] = portable.read(name)
        with ZipFile(binaries[0]) as arm, ZipFile(binaries[1]) as emulator:
            with ZipFile(binaries[2]) as windows:
                legal_files["native-inventory.json"] = native_inventory(windows, arm, emulator)
            for name in set(arm.namelist()) | set(emulator.namelist()):
                if name.startswith(("assets/notices/", "assets/OFL-")):
                    require(arm.read(name) == emulator.read(name), "ABI notice discrepancy")
                    legal_files["android/" + name] = arm.read(name)
        require(set(legal.namelist()) == set(legal_files), "Notice file list")
        for name, data in legal_files.items():
            require(data and legal.read(name) == data, "Notice mismatch " + name)


def check_manifest(root, files, write=False):
    path = root / "SHA256SUMS.txt"
    expected = manifest_bytes(root, files, digest)
    if write:
        path.write_bytes(expected)
    require(path.read_bytes() == expected, "Incomplete, malformed or stale SHA256SUMS.txt")
    print("Manifest SHA-256", digest(path))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--tools", type=Path, required=True)
    cli.add_argument("--variant", choices=("debug", "unsigned", "release"), required=True)
    cli.add_argument("--fingerprint")
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    root = args.folder.resolve()

    def asset(name):
        candidates = list(root.rglob(name))
        require(len(candidates) == 1 and not candidates[0].is_symlink(), "Expected one " + name)
        return candidates[0]

    suffix = "" if args.variant == "release" else "-" + args.variant
    apks = [asset(f"RAG-PDF-{abi}{suffix}.apk") for abi in ("arm64", "x86_64")]
    for apk in apks:
        android(apk, args.tools, args.variant, args.fingerprint)
    portable = asset("RAG-PDF-Windows-x64.zip")
    setup = asset("RAG-PDF-Windows-x64-Setup.exe")
    windows(portable, setup)
    files = apks + [portable, setup]
    if args.variant != "unsigned":
        source, notices = asset("RAG-PDF-Source.zip"), asset("RAG-PDF-Notices.zip")
        documents(source, notices, files)
        files += [source, notices]
    require({p for p in root.rglob("*") if p.is_file()} - {root / "SHA256SUMS.txt"} == set(files),
            "Unexpected candidate files")
    check_manifest(root, files, args.write)


if __name__ == "__main__":
    main()
