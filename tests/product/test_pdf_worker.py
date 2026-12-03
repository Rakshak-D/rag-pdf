"""The sandboxed worker handles hostile and unusual PDFs without affecting the server."""

import builtins
import os
from pathlib import Path
import sys
import threading

import pymupdf
import pytest

from backend.product.sandbox import SandboxError, run_worker


def extract(path: Path, tmp_path: Path, **overrides):
    options = {"timeout": 60, "memory_limit": 1024 ** 3}
    options.update({key: overrides.pop(key) for key in list(overrides) if key in {"timeout", "memory_limit", "cancel"}})
    request = {"path": str(path), "max_pages": 100, **overrides}
    return run_worker(request, temp_dir=tmp_path / "work", **options)


def make_pdf(path: Path, pages=1, text="Hello world from a test document.", rotate=0, **save):
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page(width=595, height=842)
        if text:
            page.insert_text((72, 100), f"{text} Page {index + 1}.", fontsize=12)
        if rotate:
            page.set_rotation(rotate)
    document.save(path, **save)
    document.close()
    return path


def test_text_pdf_reports_pages_and_pdf_space_rectangles(tmp_path):
    result = extract(make_pdf(tmp_path / "a.pdf", pages=2), tmp_path)
    assert result["ok"] and result["page_count"] == 2
    block = result["pages"][0]["blocks"][0]
    x0, y0, x1, y1 = block["rect"]
    assert "Hello world" in block["text"]
    assert y0 > 700 and y1 > y0  # PDF space: origin bottom-left, so near the top means large y


def test_rotated_page_keeps_unrotated_pdf_coordinates(tmp_path):
    plain = extract(make_pdf(tmp_path / "plain.pdf"), tmp_path)
    rotated = extract(make_pdf(tmp_path / "rotated.pdf", rotate=90), tmp_path)
    assert rotated["pages"][0]["rotation"] == 90
    assert rotated["pages"][0]["blocks"][0]["rect"] == plain["pages"][0]["blocks"][0]["rect"]


def test_password_protected_pdf_is_reported(tmp_path):
    path = make_pdf(tmp_path / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    assert extract(path, tmp_path) == {"ok": False, "error": "password_protected"}


def test_owner_only_encryption_opens_normally(tmp_path):
    path = make_pdf(tmp_path / "owner.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="")
    assert extract(path, tmp_path)["ok"]


def test_garbage_bytes_are_unreadable(tmp_path):
    path = tmp_path / "bad.pdf"
    path.write_bytes(b"%PDF-1.7\n" + bytes(range(256)) * 40)
    result = extract(path, tmp_path)
    assert result["ok"] is False and result["error"] in {"unreadable_pdf", "empty_pdf"}


def test_truncated_pdf_is_repaired_or_rejected_without_crashing(tmp_path):
    good = make_pdf(tmp_path / "good.pdf", pages=3).read_bytes()
    path = tmp_path / "truncated.pdf"
    path.write_bytes(good[: len(good) * 2 // 3])
    result = extract(path, tmp_path)
    assert result["ok"] in {True, False}
    if result["ok"]:
        assert result["page_count"] >= 1


def test_scanned_page_has_no_text_but_high_image_coverage(tmp_path):
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 560), 0)
    pixmap.clear_with(200)
    page.insert_image(page.rect, pixmap=pixmap)
    path = tmp_path / "scan.pdf"
    document.save(path)
    result = extract(path, tmp_path)
    assert result["ok"] and result["pages"][0]["chars"] == 0
    assert result["pages"][0]["image_coverage"] > 0.9


def test_multilingual_text_is_extracted(tmp_path):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 100), "日本語の文書です", fontname="japan", fontsize=14)
    unicode_font = Path("C:/Windows/Fonts/arial.ttf")
    if unicode_font.is_file():
        page.insert_text((72, 140), "Ελληνικά και Русский текст", fontname="uni", fontfile=str(unicode_font), fontsize=14)
    path = tmp_path / "multi.pdf"
    document.save(path)
    text = " ".join(block["text"] for block in extract(path, tmp_path)["pages"][0]["blocks"])
    assert "日本語" in text
    if Path("C:/Windows/Fonts/arial.ttf").is_file():
        assert "Русский" in text and "Ελληνικά" in text


def test_page_limit_is_enforced(tmp_path):
    result = extract(make_pdf(tmp_path / "long.pdf", pages=5), tmp_path, max_pages=3)
    assert result == {"ok": False, "error": "too_many_pages", "page_count": 5}


@pytest.mark.skipif(os.name != "nt", reason="Windows job object containment")
@pytest.mark.skipif(sys.platform != "win32", reason="Windows containment")
def test_worker_containment_refuses_memory_children_and_writes(tmp_path):
    from backend.product import sandbox

    readable = tmp_path / "readable.txt"
    readable.write_text("visible", encoding="utf-8")
    code = """
import subprocess, sys
target, readable = sys.stdin.read().split("|")
try:
    block = bytearray(200 * 1024 * 1024)
    allocated = True
except MemoryError:
    allocated = False
try:
    subprocess.run([sys.executable, "-c", "pass"], check=True)
    child = True
except Exception:
    child = False
try:
    open(target, "w").write("x")
    wrote = True
except OSError:
    wrote = False
read = open(readable).read() == "visible"
print(allocated, child, wrote, read)
"""
    work = tmp_path / "work"
    work.mkdir()
    process = sandbox.spawn_contained([sandbox.interpreter(), "-I", "-B", "-c", code], cwd=work,
                                      env=sandbox._environment(work), memory_limit=64 * 1024 * 1024)
    try:
        process.stdin.write(f"{tmp_path / 'written.txt'}|{readable}".encode())
        process.stdin.close()
        process.wait(timeout=60)
        out = process.stdout.read()
    finally:
        sandbox._release(process)
    assert sandbox.isolation_level() == "low_integrity"
    # allocation refused, child process refused, user files not writable, PDFs and libraries readable
    assert out.split() == [b"False", b"False", b"False", b"True"]
    assert not (tmp_path / "written.txt").exists()


def test_deadline_and_cancellation_kill_the_worker(tmp_path):
    path = make_pdf(tmp_path / "a.pdf", pages=50)
    with pytest.raises(SandboxError) as caught:
        extract(path, tmp_path, timeout=0.01)
    assert caught.value.code == "extraction_timeout"
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(SandboxError) as caught:
        extract(path, tmp_path, cancel=cancel)
    assert caught.value.code == "cancelled"


@pytest.mark.skipif(os.name != "posix", reason="POSIX worker startup and resource limits")
def test_worker_starts_without_using_parent_python_locks(tmp_path, monkeypatch):
    from backend.product import sandbox

    parent = os.getpid()
    original_import = builtins.__import__
    entered, release = threading.Event(), threading.Event()
    lock = threading.Lock()

    def hold():
        with lock:
            entered.set()
            release.wait()

    def guarded_import(name, *args, **kwargs):
        if name == "resource" and os.getpid() != parent:
            if not lock.acquire(timeout=2):
                raise RuntimeError("worker tried to acquire a lock held by a parent thread")
            lock.release()
        return original_import(name, *args, **kwargs)

    limit = 128 * 1024 * 1024
    code = ("import os, resource; "
            "print(resource.getrlimit(resource.RLIMIT_AS), resource.getrlimit(resource.RLIMIT_CORE), "
            "os.getsid(0) == os.getpid())")
    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert entered.wait(5)
        monkeypatch.setattr(builtins, "__import__", guarded_import)
        process = sandbox.spawn_contained([sandbox.interpreter(), "-I", "-B", "-c", code], cwd=tmp_path,
                                          env=sandbox._environment(tmp_path), memory_limit=limit)
        try:
            assert process.wait(timeout=10) == 0
            assert process.stdout.read().decode().strip() == f"({limit}, {limit}) (0, 0) True"
        finally:
            sandbox._release(process)
    finally:
        release.set()
        holder.join()


def test_overprinted_text_is_read_once(tmp_path):
    document = pymupdf.open()
    page = document.new_page()
    for _ in range(2):  # the same line drawn twice in place
        page.insert_text((72, 100), "Astronauts repaired the spectrograph in May 2009.", fontsize=11)
    path = tmp_path / "overprint.pdf"
    document.save(path)
    text = " ".join(block["text"] for block in extract(path, tmp_path)["pages"][0]["blocks"])
    assert text.count("Astronauts repaired") == 1


def test_real_overprinted_caption_is_reconstructed():
    from backend.product.sandbox import run_worker

    root = Path(__file__).resolve().parents[2]
    result = run_worker({"path": str(root / "data/pdf/highlights_of_hubbles_exploration_of_the_universe.pdf"), "max_pages": 50},
                        temp_dir=root / ".local-temp" / "pytest-worker", timeout=120, memory_limit=2 * 1024 ** 3)
    page = " ".join(block["text"] for block in result["pages"][1]["blocks"])
    assert "Spectrograph during the final Hubble servicing mission in May 2009." in page
    assert page.count("Cover image: Veil Nebula") == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows containment")
@pytest.mark.parametrize("failure", [OSError("token unavailable"), SandboxError("sandbox_unavailable")])
def test_worker_refuses_weaker_containment(tmp_path, monkeypatch, failure):
    from backend.product import sandbox

    def refuse(*args, **kwargs):
        raise failure

    def unexpected_spawn(*args, **kwargs):
        pytest.fail("attempted to start an unrestricted worker")

    monkeypatch.setattr(sandbox, "_spawn_windows", refuse)
    monkeypatch.setattr(sandbox.subprocess, "Popen", unexpected_spawn)
    pdf = tmp_path / "sample.pdf"
    make_pdf(pdf)
    with pytest.raises(SandboxError, match="sandbox_unavailable"):
        extract(pdf, tmp_path)
