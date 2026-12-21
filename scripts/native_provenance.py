"""Verify reviewed upstream inputs and inventory native files without executing them."""
import io
import json
import re
import tarfile
from hashlib import sha256
from pathlib import PurePosixPath

# PyPI cp310-abi3-win_amd64, PyMuPDF 1.28.2. Hash sorted JSON of retained path -> SHA-256.
WHEEL_SHA = "ebd244918798502d7b4504c90410d1711a4d7675a32584ca30f1bab419ecbffe"
WHEEL_CONTENT = "c5497163b7b3873e93db3d067aaec8fcfdc1d2cf0177b548c79e9b439037da2a"
WEBVIEW = {
    "Microsoft.Web.WebView2.Core.dll": "e0d7ce1a7cd11f5ba3ca15986eef8fee405b40b72aa69d0fa98030baa910b9e7",
    "Microsoft.Web.WebView2.WinForms.dll": "8427511721a4cb7ada8d0e4466a46ef34106a20f9dfdf51f3ff0b12d969ec494",
    "WebView2Loader.dll": "aab9cedc175f7c4173a864e4d8b5708ccde7a2bd5fd07ea7365e85944e6aaff3",
}


def check_windows(archive):
    prefix = "runtime/Lib/site-packages/"
    for name in archive.namelist():
        if re.fullmatch(r"(?:vcruntime|msvcp|concrt|vcomp|vccorlib)14[^/]*\.dll",
                        PurePosixPath(name).name, re.I):
            raise ValueError("Windows requires the system-installed VC++ runtime")
    extensions = {
        "numpy/fft/_pocketfft_umath.cp313-win_amd64.pyd":
            "8f8f250e87ac3cc59e337c14c5e8f14cdaa6c8778bb1ea1bc2f732208b1467bd",
        "numpy/_core/_multiarray_umath.cp313-win_amd64.pyd":
            "15651c174a3b24aab5b7793aafd53cee8f5a5c3a7fb4b925c68f251519e9605b",
    }
    for name, expected in extensions.items():
        if sha256(archive.read(prefix + name)).hexdigest() != expected:
            raise ValueError("Unexpected NumPy system runtime linkage")
    info = "pymupdf-1.28.2.dist-info/"
    generated = {info + n for n in ("INSTALLER", "REQUESTED", "RECORD")}
    members = {}
    for path in archive.namelist():
        if path.startswith(prefix) and not path.endswith("/"):
            name = path[len(prefix):]
            if name.startswith(("pymupdf/", "fitz/", info)) and name not in generated:
                members[name] = sha256(archive.read(path)).hexdigest()
    if sha256(json.dumps(members, sort_keys=True).encode("utf-8")).hexdigest() != WHEEL_CONTENT:
        raise ValueError("PyMuPDF runtime differs from the 117 retained upstream wheel members")
    for name, expected in WEBVIEW.items():
        if sha256(archive.read(name)).hexdigest() != expected:
            raise ValueError("WebView2 SDK mismatch " + name)


def native_inventory(windows, arm, emulator):
    files = {}
    for platform, archive in (("windows", windows), ("android", arm), ("android", emulator)):
        for name in archive.namelist():
            if name.lower().endswith((".so", ".dll", ".exe", ".pyd")):
                files[platform + "/" + name] = sha256(archive.read(name)).hexdigest()
    return (json.dumps({"pymupdf_wheel_sha256": WHEEL_SHA, "files_sha256": files},
                       sort_keys=True, indent=2) + "\n").encode("utf-8")


def mupdf_notices(source):
    # Supplemental upstream notices. Source directories do not imply static linkage.
    pattern = re.compile(r"(?:COPYING|LICEN[CS]E|COPYRIGHT|FTL|NOTICE|PATENTS|AUTHORS|leptonica-license)(?:[.-].*)?", re.I)
    result = {}
    with tarfile.open(fileobj=io.BytesIO(source.read("upstream/mupdf-1.28.2-source.tar.gz")), mode="r:gz") as tar:
        for member in tar:
            name = PurePosixPath(member.name)
            if not member.isfile() or name.parts[:2] != ("mupdf-1.28.2-source", "thirdparty"):
                continue
            if not pattern.fullmatch(name.name) and name.parts[2:] != ("libjpeg", "README"):
                continue
            if ".." in name.parts or member.size > 2_000_000:
                raise ValueError("Unexpected upstream notice")
            result["windows/" + name.as_posix()] = tar.extractfile(member).read()
    if len(result) != 36:
        raise ValueError("Unexpected MuPDF source notice inventory")
    return result
