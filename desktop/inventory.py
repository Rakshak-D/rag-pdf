"""Check the assembled Windows tree and write a package / notice inventory."""
import json
import sys
from hashlib import sha256
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def inspect(folder: Path):
    site = folder / "runtime/Lib/site-packages"
    if (site / "pymupdf/__main__.py").exists() or any((site / "bin").glob("*.exe")):
        raise ValueError("Unexpected runtime command-line tools")
    components = {}

    def record(name, version, files):
        paths = {p.relative_to(folder).as_posix(): sha256(p.read_bytes()).hexdigest()
                 for p in files if p.is_file() and p.stat().st_size}
        if not paths or name in components:
            raise ValueError(f"Missing notice or duplicate component: {name}")
        components[name] = {"version": version, "notices_sha256": paths}

    pins = dict(line.split("==") for file in ["requirements.txt", "requirements/compact.txt"]
                for line in (ROOT / file).read_text(encoding="utf-8").splitlines() if "==" in line)
    for dist in distributions(path=[str(site)]):
        name = dist.metadata["Name"].lower().replace("-", "_")
        if dist.version != pins.pop(name):
            raise ValueError(f"Unexpected version of {name}")
        notices = [site / path for path in dist.files or []
                   if path.name.upper().startswith(("LICENSE", "COPYING", "THIRDPARTYNOTICES"))]
        if name == "pymupdf":
            agpl = folder / "notices/AGPL-3.0-only.txt"
            if agpl.read_bytes() != (ROOT / "desktop/notices" / agpl.name).read_bytes():
                raise ValueError("AGPL notice mismatch")
            notices.append(agpl)
        record(name, dist.version, notices)
    if pins:
        raise ValueError(f"Missing wheels: {sorted(pins)}")
    record("RAG-PDF", "1.1.0", [folder / "LICENSE", folder / "LICENSE-MIT.txt"])
    record("CPython", "3.13.17", [folder / "runtime/LICENSE.txt", folder / "notices/CPython-dependencies.txt"])
    record("WebView2 SDK", "1.0.4402.50", [folder / "WebView2-LICENSE.txt",
                                           folder / "notices/WebView2-NOTICE.txt"])
    packages = json.loads((ROOT / "frontend/package-lock.json").read_text(encoding="utf-8"))["packages"]
    for name in ("cookie", "set-cookie-parser", "react", "react-dom", "react-router",
                 "react-router-dom", "scheduler", "pdfjs-dist"):
        module = "node_modules/" + name
        installed = json.loads((ROOT / "frontend" / module / "package.json").read_text(encoding="utf-8"))
        if installed["version"] != packages[module]["version"]:
            raise ValueError(f"Unexpected npm version: {name}")
        record(name, installed["version"], (folder / "notices").glob(name + "-LICENSE*"))
    for name in ["IBM-Plex-Mono", "InstrumentSans", "Newsreader"]:
        record(name, None, [folder / "frontend/dist/fonts" / f"OFL-{name}.txt"])
    for path in folder.rglob("*"):
        if path == site / "certifi/cacert.pem" and b"PRIVATE KEY" not in path.read_bytes():
            continue
        if path.suffix.lower().startswith((".sqlite", ".dpapi", ".pending", ".pdf", ".jks",
                                           ".keystore", ".db", ".pem", ".pfx")) or path.name == ".env":
            raise ValueError("Unexpected private file type in package")
    components["pymupdf"]["packaging"] = (
        "RAG-PDF 2026-12-18. Excluded CLI __main__.py and launcher (CVE-2026-82035). "
        "Upstream wheel metadata describes the original distribution.")
    (folder / "notices/inventory.json").write_text(
        json.dumps(components, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    inspect(Path(sys.argv[1]).resolve())
