"""Probe an extracted Windows engine with synthetic data, including a cold and warm start.

The native WebView host has its own build-time check. Run this with the development interpreter.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time

import httpx
import psutil

from backend.product.compact import MINI
from tests.product.conftest import pdf_bytes


def check(package, home, compact, first):
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith(("_API_KEY", "_TOKEN", "_SECRET"))}
    env["LOCALAPPDATA"] = str(home)
    start = time.perf_counter()
    engine = subprocess.Popen([str(package / "runtime/python.exe"), "-B", "engine.py"], cwd=package,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    process = psutil.Process(engine.pid)
    result = {}
    try:
        token = engine.stdout.readline().decode().strip()
        assert token
        # A redirected .NET writer can flush a preamble before any app data.
        if first:
            engine.stdin.write(b"\xef\xbb\xbf")
            engine.stdin.flush()
        result["ready_ms"] = round(1000*(time.perf_counter()-start))
        result["ready_rss"] = process.memory_info().rss
        with httpx.Client(base_url="http://127.0.0.1:5197", trust_env=False, timeout=20) as client:
            assert client.get("/api/health").status_code == 403
            client.headers.update({"X-RAG-Desktop": token, "X-RAG-PDF": "1"})
            assert client.get("/").is_success
            if first:
                assert not client.get("/api/documents").json()["documents"]
                settings = {"keyword_only": True}
                if compact:
                    settings = {"keyword_only": False, "embedding_model": MINI, "retrieval_mode": "text"}
                assert client.put("/api/settings", json=settings).is_success
                for provider in ("xAI", "Gemini"):
                    fixture = {"provider": provider, "model": provider.lower(), "key": secrets.token_hex()}
                    assert client.put("/api/generation", json=fixture).is_success
                pdf = pdf_bytes(*["A doctor arrived in an ambulance." if i == 6 else "Boat racing in June."
                                  for i in range(10)])
                start = time.perf_counter()
                assert client.post("/api/documents", content=pdf, headers={
                    "Content-Type": "application/pdf", "X-Filename": "Sample.pdf"}).is_success
                for _ in range(500):
                    doc = client.get("/api/documents").json()["documents"][0]
                    if doc["status"] in {"ready", "failed"}:
                        break
                    time.sleep(.05)
                assert doc["status"] == "ready"
                result["index_ms"] = round(1000*(time.perf_counter()-start))
                if compact:
                    assert doc["embedding_model"] == MINI
            else:
                status = client.get("/api/status").json()
                generation = status["generation"]
                assert generation["has_key"] and generation["model"] == "gemini"
                assert generation["profiles"]["xAI"]["has_key"]
                assert client.put("/api/generation", json={"provider": "xAI", "key": ""}).is_success
                restored = client.get("/api/status").json()["generation"]
                assert restored["provider"] == "xAI" and restored["model"] == "xai" and restored["has_key"]
                assert restored["profiles"]["Gemini"]["has_key"]
                assert client.put("/api/generation", json={"provider": "Ollama"}).is_success
            for query in (["physician", "doctor"] if compact else ["doctor"]):
                start = time.perf_counter()
                search = client.get("/api/search", params={"q": query}).json()
                result[query + "_ms"] = round(1000*(time.perf_counter()-start), 2)
                assert search["passages"][0]["page"] == 7
                assert search["semantic"] == bool(compact)
            result["peak_working_set"] = process.memory_info().peak_wset
            result["disk_bytes"] = sum(p.stat().st_size for p in home.rglob("*") if p.is_file())
    finally:
        engine.stdin.close()
        assert engine.wait(timeout=30) == 0
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("--encoders", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=Path(".local-temp").resolve(), ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        if args.encoders:
            name = MINI.partition(":")[2]
            shutil.copytree(args.encoders / name, root / "RAG-PDF/State/encoders" / name)
        for cold in (True, False):
            check(args.package.resolve(), root, args.encoders, cold)
