"""Exercise the actual staged interpreter and require system VC++ resolution."""
import ctypes
import os
import subprocess
import sys
from pathlib import Path


def probe():
    import numpy as np
    import onnxruntime
    import pymupdf

    if (np.dot([1, 2], [2, 1]) != 4 or not np.allclose(np.fft.fft([1, 2]), [3, -1])
            or not onnxruntime.get_available_providers() or pymupdf.VersionBind != "1.28.2"):
        raise ValueError("Packaged runtime smoke check failed")
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetModuleHandleW.restype = ctypes.c_void_p
    for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"):
        handle = kernel.GetModuleHandleW(dll)
        path = ctypes.create_unicode_buffer(32768)
        if not handle or not kernel.GetModuleFileNameW(ctypes.c_void_p(handle), path, len(path)):
            raise ValueError("Missing runtime module " + dll)
        if Path(path.value) != Path(os.environ["SystemRoot"]) / "System32" / dll:
            raise ValueError("Non-system runtime module " + dll)
        print("Loaded system", dll)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        probe()
    else:
        runtime = Path(sys.argv[1]).resolve()
        subprocess.run([runtime / "python.exe", "-B", Path(__file__).resolve()], check=True, cwd=runtime)
