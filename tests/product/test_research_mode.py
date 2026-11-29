"""--research mounts the preserved research APIs behind the application boundary."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from backend.product.config import AppConfig
from backend.product.server import create_app


pytest.importorskip("chromadb", reason="research dependencies are not installed")


def test_research_workbench_is_served_in_process(tmp_path, monkeypatch):
    for name, folder in {"RAG_WORKBENCH_DATA_DIR": "research-library", "RAG_WORKBENCH_INDEX_STORAGE_ROOT": "indexes",
                         "RAG_WORKBENCH_LOCAL_STATE_DIR": "research-state"}.items():
        monkeypatch.setenv(name, str(tmp_path / folder))
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>RAG-PDF</title>", encoding="utf-8")
    (dist / "research.html").write_text("<title>RAG-PDF Research Workbench</title>", encoding="utf-8")
    config = AppConfig.from_environment({}, library_dir=tmp_path / "library", state_dir=tmp_path / "state",
                                        temp_dir=tmp_path / "tmp", frontend_dist=dist, research_enabled=True,
                                        ollama_url="http://127.0.0.1:9")
    with TestClient(create_app(config), base_url="http://127.0.0.1:5173") as client:
        assert client.get("/health").json()["status"] == "ok"  # legacy ordinary API, token injected server-side
        assert client.get("/api/v1/jobs").status_code == 200
        assert client.get("/bootstrap-api/v1/bootstrap/status").json()["mode"] == "bootstrap"
        assert "Research Workbench" in client.get("/research/jobs").text
        assert "Research Workbench" not in client.get("/").text
        # The legacy UI's state changes are accepted only from this origin.
        assert client.post("/api/v1/jobs/evaluations", json={}).status_code == 403
        assert client.post("/api/v1/jobs/evaluations", json={}, headers={"Origin": "http://127.0.0.1:5173"}).status_code != 403
        # A browser-supplied credential is replaced, never forwarded.
        assert client.get("/api/v1/jobs", headers={"Authorization": "Bearer wrong"}).status_code == 200
        assert client.get("/api/status").json()["research_enabled"] is True


def test_research_paths_are_closed_when_disabled(tmp_path):
    config = AppConfig.from_environment({}, library_dir=tmp_path / "library", state_dir=tmp_path / "state",
                                        temp_dir=tmp_path / "tmp", frontend_dist=tmp_path / "dist", ollama_url="http://127.0.0.1:9")
    with TestClient(create_app(config), base_url="http://127.0.0.1:5173") as client:
        assert client.get("/api/v1/jobs").status_code == 404
        assert client.get("/research/").status_code in {404, 503}
