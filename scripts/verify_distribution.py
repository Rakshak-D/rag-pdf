"""Read-only content checks for local RAG-PDF evaluation artifacts."""
import argparse
import hashlib
import json
import struct
import zipfile
from pathlib import Path, PurePosixPath

if __package__:
    from .native_provenance import PDFIUM, check_windows
else:
    from native_provenance import PDFIUM, check_windows


# Three sub-kilobyte example graphs are part of the pinned ONNX Runtime wheel.
ORT_EXAMPLES = {
    "logreg_iris.onnx": "8224784c98d73412d9fd99abcd57a38568bd590980d0fbe5916464531c52e8fc",
    "mul_1.onnx": "71f431c4e9321ec6fbeb158d02ed240459a7dcc98673fa79a4f439ce42efaf10",
    "sigmoid.onnx": "5340aba67a7e3475162ad794378af55f1718f55f9a5d74b4af60ecc7f7a624b6"
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_elf(blob):
    require(blob[:6] == b"\x7fELF\x02\x01", "Expected ELF64 little-endian")
    start = struct.unpack_from("<Q", blob, 32)[0]
    stride, count = struct.unpack_from("<HH", blob, 54)
    segments = [struct.unpack_from("<IIQQQQQQ", blob, start + stride * n) for n in range(count)]
    loads = [p for p in segments if p[0] == 1]
    require(loads and all(p[7] >= 16384 and (p[2]-p[3]) % 16384 == 0 for p in loads),
            "Native library lacks 16 KiB segment alignment")
    for segment in segments:
        if segment[0] == 0x6474E552:  # GNU_RELRO, rounded up by the loader
            end = segment[3] + segment[6]
            rounded = (end + 16383) & ~16383
            if rounded != end:
                require(not any(p[1] & 2 and p[3] < rounded and p[3] + p[6] > end for p in loads),
                        "Writable data shares a 16 KiB RELRO page")


def verify(file, name_hint=None):
    with zipfile.ZipFile(file) as archive:
        names = set(archive.namelist())
        require(len(names) == len(archive.infolist()) and archive.testzip() is None, "ZIP integrity error")
        for name in names:
            path = PurePosixPath(name)
            require(not path.is_absolute() and ".." not in path.parts and ":" not in name and "\\" not in name,
                    "Unexpected path")
            if path.suffix.lower() == ".onnx":
                require(file.suffix == ".zip" and str(path.parent) == "runtime/Lib/site-packages/onnxruntime/datasets"
                        and archive.getinfo(name).file_size < 1024
                        and hashlib.sha256(archive.read(name)).hexdigest() == ORT_EXAMPLES.get(path.name),
                        "Unexpected model in distribution")
            require(path.suffix.lower() not in {".pdf", ".sqlite", ".sqlite3", ".db", ".dpapi", ".pfx", ".jks",
                                                ".keystore", ".p12", ".key", ".gguf", ".safetensors"}
                    and not path.name.lower().startswith(".env")
                    and not path.name.lower().endswith(("-wal", "-shm")), "Unexpected data in distribution")
        root = Path(__file__).resolve().parents[1]
        prefix = "assets/notices/" if file.suffix == ".apk" else ""
        for notice in ("LICENSE", "LICENSE-MIT.txt"):
            filename = "AGPL-3.0-only.txt" if prefix and notice == "LICENSE" else notice
            require(archive.read(prefix + filename).splitlines() == (root / notice).read_bytes().splitlines(),
                    "Project license mismatch")
        if file.suffix == ".apk":
            abi = Path(name_hint or file).stem.split("-")[2]
            if abi == "arm64":
                abi = "arm64-v8a"
            require(abi in {"arm64-v8a", "x86_64"}, "Unknown ABI")
            libs = [x for x in names if x.endswith(".so")]
            expected = ("onnxruntime", "onnxruntime4j_jni", "pdfium", "pdfiumandroid")
            require(set(libs) == {f"lib/{abi}/lib{name}.so" for name in expected}, "Unexpected native set")
            require(hashlib.sha256(archive.read(f"lib/{abi}/libpdfium.so")).hexdigest() == PDFIUM[abi],
                    "PDFium differs from chromium/6322")
            require(hashlib.sha256(archive.read("assets/notices/PDFium-6322.txt")).hexdigest()
                    == "1ff8076a5b947df188e82cc1a05761622bee30b62c8f646c312e7dbd428eefa1",
                    "PDFium combined upstream license mismatch")
            for lib in libs:
                verify_elf(archive.read(lib))
            for notice in ("RAG-PDF", "ONNX-Runtime", "ThirdPartyNotices", "PdfiumAndroid", "PDFium", "Apache-2.0"):
                require(archive.read(f"assets/notices/{notice}.txt"), "Missing Android notice")
            fonts = Path(__file__).resolve().parents[1] / "frontend/public/fonts"
            for asset in (*fonts.glob("*.ttf"), *fonts.glob("OFL-*.txt")):
                packaged = archive.read(f"assets/{asset.name}")
                original = asset.read_bytes()
                require(packaged == original if asset.suffix == ".ttf" else packaged.splitlines() == original.splitlines(),
                        f"Android font or notice differs from desktop: {asset.name}")
        else:
            require({"RAG-PDF.exe", "RAG-PDF.exe.config", "runtime/python.exe", "LICENSE", "frontend/dist/THIRD-PARTY.txt"} <= names,
                    "Missing portable components")
            require(not any(n.endswith(("pymupdf/__main__.py", "pymupdf.exe", "Smoke.exe")) for n in names),
                    "Unexpected executable tool")
            check_windows(archive)
            require(archive.read("notices/CPython-dependencies.txt").splitlines() ==
                    (root / "desktop/notices/CPython-dependencies.txt").read_bytes().splitlines(),
                    "CPython dependency notice mismatch")
            manifest = json.loads(archive.read("notices/inventory.json"))
            require("pymupdf" in manifest and "WebView2 SDK" in manifest, "Incomplete inventory")
            records = [(path, digest) for item in manifest.values()
                       for path, digest in item["notices_sha256"].items()]
            for path, digest in records:
                require(hashlib.sha256(archive.read(path)).hexdigest() == digest, "Notice hash mismatch")
            print(len(manifest), "indexed components,", len(records), "notice hashes")
        print(file.name, len(names), "members,", sum(i.file_size for i in archive.infolist()), "expanded bytes")
    print(hashlib.sha256(file.read_bytes()).hexdigest(), file.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("files", type=Path, nargs="+")
    for artifact in parser.parse_args().files:
        verify(artifact)
