"""Synthetic timing probe. Run from repository root with the test environment and psutil."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx
import psutil
import pymupdf


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop(process):
    # Windows venv launchers have one child interpreter. Only touch our own tree.
    if process.poll() is None:
        for child in psutil.Process(process.pid).children(recursive=True):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        process.terminate()
        process.wait(timeout=10)


def probe(root, fake_port, app_port):
    env = dict(os.environ, RAG_PDF_OLLAMA_URL=f"http://127.0.0.1:{fake_port}", RAG_PDF_RESEARCH_PYTHON="off",
               **{"RAG_PDF_" + k + "_DIR": str(root / k) for k in ("LIBRARY", "STATE", "TEMP")})
    with pymupdf.open() as pdf:
        for i in range(10):
            metal = "quartz" if i == 6 else "iron"
            pdf.new_page().insert_text((60, 80), f"Voyager mission. The {metal} sensor on page {i+1} detected oxygen.")
        payload = pdf.tobytes()
    with httpx.Client(base_url=f"http://127.0.0.1:{app_port}", headers={"X-RAG-PDF": "1"}, trust_env=False) as c:
        start = time.perf_counter()
        app = subprocess.Popen([sys.executable, "-m", "backend.product", "--port", str(app_port)], env=env)
        try:
            while time.perf_counter() - start < 20:
                assert app.poll() is None
                try:
                    if c.get("/api/health").is_success:
                        break
                except httpx.HTTPError:
                    time.sleep(0.04)
            else:
                raise TimeoutError("Engine startup")
            print("Health latency (s)", time.perf_counter() - start)
            p = psutil.Process(app.pid)
            print("RSS at health (bytes)", [x.memory_info().rss for x in [p, *p.children()]])
            start = time.perf_counter()
            c.post("/api/documents", content=payload, headers={
                "Content-Type": "application/pdf", "X-Filename": "Mission.pdf"}).raise_for_status()
            for _ in range(300):
                doc = c.get("/api/documents").json()["documents"][0]
                if doc["status"] == "ready":
                    break
                time.sleep(0.05)
            assert doc["status"] == "ready"
            print("Import to ready (s)", time.perf_counter() - start)
            start = time.perf_counter()
            result = c.get("/api/search?q=quartz").json()
            print("Search (ms)", (time.perf_counter() - start) * 1000)
            assert result["passages"][0]["page"] == 7 and result["passages"][0]["rects"]
            print("Library, state and temp (bytes)", sum(x.stat().st_size for x in root.rglob("*") if x.is_file()))
        finally:
            stop(app)


if __name__ == "__main__":
    Path(".local-temp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=".local-temp") as folder:
        fake_port = port()
        fake = subprocess.Popen([sys.executable, "-m", "tests.support.fake_ollama", "--port", str(fake_port)])
        try:
            probe(Path(folder).resolve(), fake_port, port())
        finally:
            stop(fake)
