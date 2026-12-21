"""Prepare a *staged* CPython distribution for the installed x64 VC++ v14 runtime.

Only two unsigned, hash-pinned NumPy extensions import the wheel-specific
MSVCP140 filename. Restore their normal system import and fix wheel metadata.
No Microsoft binary is edited or redistributed.
"""
import base64
import csv
import hashlib
import sys
from pathlib import Path

DLL = "msvcp140-263139962577ecda4cd9469ca360a746.dll"
EXTENSIONS = {
    "numpy/fft/_pocketfft_umath.cp313-win_amd64.pyd":
        "1d84a17386ecd838e53ad87ed47d4bfb4ecd6989608a035075fbd9903e4015ee",
    "numpy/_core/_multiarray_umath.cp313-win_amd64.pyd":
        "64b08945fb969e50f56fa2e993f018e3eeaa14c077f24efbf3b4cb0bb0606a6a",
}


def restore_import(data, expected):
    import pefile

    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Unreviewed NumPy extension")
    with pefile.PE(data=data, fast_load=True) as pe:
        if pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size:
            raise ValueError("Expected unsigned upstream NumPy extension")
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        matches = [imp for imp in pe.DIRECTORY_ENTRY_IMPORT if imp.dll.decode("ascii") == DLL]
        if len(matches) != 1:
            raise ValueError("Unexpected NumPy runtime dependency")
        name = b"MSVCP140.dll".ljust(len(DLL), b"\0")
        if not pe.set_bytes_at_rva(matches[0].struct.Name, name):
            raise ValueError("Unable to restore NumPy runtime import")
        pe.OPTIONAL_HEADER.CheckSum = pe.generate_checksum()
        result = pe.write()
    with pefile.PE(data=result, fast_load=True) as check:
        if DLL.encode() in result or not check.verify_checksum():
            raise ValueError("NumPy dependency update failed")
    return result


def prepare(runtime, tool):
    if hashlib.sha256(tool.read_bytes()).hexdigest() != (
            "76f8b485dcd3b1bb8166f1128d395fa3d87af26360c2358fb75b80019b957c6f"):
        raise ValueError("Unexpected pefile wheel")
    sys.path.insert(0, str(tool))
    site = runtime / "Lib/site-packages"
    record = site / "numpy-2.2.6.dist-info/RECORD"
    with record.open(encoding="utf-8", newline="") as source:
        rows = list(csv.reader(source))
    replacements = {path: restore_import((site / path).read_bytes(), digest)
                    for path, digest in EXTENSIONS.items()}
    bundled = "numpy.libs/" + DLL
    if not {*EXTENSIONS, bundled}.issubset({row[0] for row in rows}):
        raise ValueError("Unexpected NumPy RECORD")
    for row in rows:
        if row[0] in replacements:
            data = replacements[row[0]]
            (site / row[0]).write_bytes(data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            row[1:] = ["sha256=" + digest, str(len(data))]
    (site / bundled).unlink()
    with record.open("w", encoding="utf-8", newline="") as output:
        csv.writer(output, lineterminator="\n").writerows(row for row in rows if row[0] != bundled)


if __name__ == "__main__":
    folder, wheel = map(Path, sys.argv[1:])
    cache = Path(__file__).resolve().parents[1] / ".local-temp"
    if folder.resolve().parent.parent != cache or not folder.parent.name.startswith("windows-"):
        raise SystemExit("Expected a new Windows packaging directory")
    prepare(folder, wheel)
