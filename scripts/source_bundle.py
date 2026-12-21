"""Stage source and notices for the checked-out build, without local or untracked files."""
import argparse
import json
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

if __package__:
    from .native_provenance import mupdf_notices, native_inventory
else:
    from native_provenance import mupdf_notices, native_inventory

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "pymupdf-1.28.2.tar.gz": (
        "https://files.pythonhosted.org/packages/a3/fb/b6761fa2d5266f2cdb24c3b91f4023070ab7848381417678e7a289a1d52a/",
        "5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249"),
    "mupdf-1.28.2-source.tar.gz": (
        "https://mupdf.com/downloads/archive/",
        "44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156"),
    "certifi-2026.11.20.tar.gz": (
        "https://files.pythonhosted.org/packages/51/33/4cd27639502f010084bcef7a2036391dd637439901341ce1a530f36f6e51/",
        "af1cb240a8133f105aa52684a3a3258339d7f2fd0bd4e2812698ff5cf5588c4e"),
}


def git(*args):
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", *args], cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("Commit or isolate changes first")
    revision = git("rev-parse", "HEAD").decode().strip()
    out = args.output.resolve()
    out.mkdir(exist_ok=True, parents=True)
    def asset(name):
        paths = list(out.rglob(name))
        if len(paths) != 1:
            raise ValueError(f"Expected exactly one {name}")
        return paths[0]

    # Draft staging also contains unsigned APKs. Only bind the inspected, signed files.
    suffix = "-debug" if any(out.rglob("RAG-PDF-arm64-debug.apk")) else ""
    apk, emulator = (asset(f"RAG-PDF-{abi}{suffix}.apk") for abi in ("arm64", "x86_64"))
    portable = asset("RAG-PDF-Windows-x64.zip")
    setup = asset("RAG-PDF-Windows-x64-Setup.exe")
    binaries = {p.name: sha256(p.read_bytes()).hexdigest() for p in (apk, emulator, portable, setup)}
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        source = Path(tmp) / "RAG-PDF-Source.zip"
        notes = Path(tmp) / "RAG-PDF-Notices.zip"
        git("archive", "--format=zip", "--prefix=rag-pdf/", "-o", str(source), revision)
        with ZipFile(source, "a") as z:
            for path in z.namelist():
                if Path(path).suffix.lower() in {".keystore", ".jks", ".key", ".pfx", ".db", ".sqlite3", ".exe", ".apk"} \
                        or Path(path).name.startswith(".env"):
                    raise ValueError("Private file type in source")
            z.writestr("BUILD.json", json.dumps({
                "commit": revision, "upstream": SOURCES, "binaries_sha256": binaries,
            }, indent=2))
            for name, (base, expected) in SOURCES.items():
                local = args.cache / name if args.cache else None
                if local and local.is_file():
                    data = local.read_bytes()
                else:
                    with urlopen(base + name, timeout=120) as stream:
                        data = stream.read(300_000_000)
                if sha256(data).hexdigest() != expected:
                    raise ValueError("Unexpected upstream source " + name)
                z.writestr("upstream/" + name, data)
        with ZipFile(notes, "w", compression=ZIP_DEFLATED) as z:
            for name in ("LICENSE", "LICENSE-MIT.txt", "docs/operations/redistribution.md"):
                z.writestr(Path(name).name, git("show", revision + ":" + name))
            with ZipFile(source) as src:
                for name, data in sorted(mupdf_notices(src).items()):
                    z.writestr(name, data)
            with ZipFile(portable) as windows, ZipFile(apk) as android, ZipFile(emulator) as other:
                z.writestr("native-inventory.json", native_inventory(windows, android, other))
                inventory = json.loads(windows.read("notices/inventory.json"))
                files = {name for item in inventory.values() for name in item["notices_sha256"]}
                for name in sorted(files | {"notices/inventory.json", "frontend/dist/THIRD-PARTY.txt"}):
                    data = windows.read(name)
                    for item in inventory.values():
                        expected = item["notices_sha256"].get(name)
                        if expected and sha256(data).hexdigest() != expected:
                            raise ValueError("Windows notice hash mismatch")
                    z.writestr("windows/" + name, data)
                for name in sorted(android.namelist()):
                    if name.startswith(("assets/notices/", "assets/OFL-")):
                        data = android.read(name)
                        if other.read(name) != data:
                            raise ValueError("Android notice mismatch between ABIs")
                        z.writestr("android/" + name, data)
        for item in (source, notes):
            with ZipFile(item) as z:
                if z.testzip():
                    raise ValueError("Broken archive")
            item.replace(out / item.name)
    print("Source snapshot", revision, "requires release-specific rights and rebuild review")


if __name__ == "__main__":
    main()
