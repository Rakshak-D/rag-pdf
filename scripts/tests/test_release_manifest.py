import unittest
from pathlib import PurePosixPath, PureWindowsPath

from scripts.release_manifest import manifest_bytes


class ReleaseManifest(unittest.TestCase):
    def assert_portable(self, names):
        # Written explicitly in UTF-8 lexical order, independent of the test host.
        expected = "".join("a" * 64 + "  " + name + "\n" for name in names).encode("utf-8")
        for root in (PureWindowsPath("C:/artifacts"), PurePosixPath("/artifacts")):
            with self.subTest(root=root):
                files = [root / name for name in reversed(names)]
                result = manifest_bytes(root, files, lambda _: "a" * 64)
                self.assertEqual(result, expected)

    def test_windows_build_to_linux_signing(self):
        self.assert_portable([
            "RAG-PDF-Windows-x64-Setup.exe", "RAG-PDF-Windows-x64.zip",
            "RAG-PDF-arm64-unsigned.apk", "RAG-PDF-x86_64-unsigned.apk",
        ])

    def test_signed_candidate(self):
        self.assert_portable([
            "RAG-PDF-Notices.zip", "RAG-PDF-Source.zip",
            "RAG-PDF-Windows-x64-Setup.exe", "RAG-PDF-Windows-x64.zip",
            "RAG-PDF-arm64.apk", "RAG-PDF-x86_64.apk",
        ])

    def test_debug_shelf(self):
        self.assert_portable([
            "Android/RAG-PDF-arm64-debug.apk", "Android/RAG-PDF-x86_64-debug.apk",
            "Compliance/RAG-PDF-Notices.zip", "Compliance/RAG-PDF-Source.zip",
            "Windows/RAG-PDF-Windows-x64-Setup.exe", "Windows/RAG-PDF-Windows-x64.zip",
        ])

    def test_utf8_and_invalid_names(self):
        self.assert_portable(["test/é.pdf", "test/ಕ.pdf"])
        for invalid in ("../file", "file\nname", "file\rname", "file\\name"):
            with self.assertRaises(ValueError):
                manifest_bytes(PurePosixPath("."), [PurePosixPath(invalid)], lambda _: "a" * 64)
