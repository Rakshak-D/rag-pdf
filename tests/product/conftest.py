from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any

import pymupdf
import pytest
from starlette.testclient import TestClient

from backend.product.config import AppConfig
from backend.product.server import create_app
from tests.support.fake_ollama import FakeOllama, running_fake_ollama


HEADERS = {"X-RAG-PDF": "1"}


@dataclass
class Harness:
    client: TestClient
    fake: FakeOllama
    config: AppConfig
    app: Any

    def upload(self, data: bytes, name: str = "doc.pdf") -> dict[str, Any]:
        response = self.client.post("/api/documents", content=data, headers={**HEADERS, "Content-Type": "application/pdf", "X-Filename": name})
        assert response.status_code in {200, 201}, response.text
        return response.json()["document"]

    def wait_document(self, document_id: str, statuses=("ready", "failed"), timeout: float = 30) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            document = self.client.get(f"/api/documents/{document_id}").json()
            if document["status"] in statuses:
                return document
            time.sleep(0.05)
        raise AssertionError(f"document did not reach {statuses}: {document}")

    def post(self, path: str, body: dict | None = None):
        return self.client.post(path, json=body or {}, headers=HEADERS)

    def ask(self, conversation_id: str, question: str) -> list[dict[str, Any]]:
        """The answer's events. A title event, sent after the answer when a title is written, is kept in ``titles``."""
        with self.client.stream("POST", f"/api/conversations/{conversation_id}/messages", json={"content": question}, headers=HEADERS) as response:
            assert response.status_code == 200, response.read()
            events = [json.loads(line) for line in response.iter_lines() if line]
        self.titles = [event for event in events if event["type"] == "title"]
        return answer_events(events)


def answer_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The events up to and including the answer's end (titles follow it)."""
    return [event for event in events if event["type"] != "title"]


def pdf_bytes(*pages: str) -> bytes:
    document = pymupdf.open()
    for text in pages:
        page = document.new_page(width=595, height=842)
        page.insert_textbox(pymupdf.Rect(60, 60, 535, 780), text, fontsize=11)
    data = document.tobytes()
    document.close()
    return data


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[Harness]:
    with running_fake_ollama() as (fake, url):
        config = AppConfig.from_environment(
            {}, library_dir=tmp_path / "library", state_dir=tmp_path / "state", temp_dir=tmp_path / "tmp",
            frontend_dist=tmp_path / "dist", ollama_url=url,
        )
        app = create_app(config)
        with TestClient(app, base_url="http://127.0.0.1:5173") as client:
            yield Harness(client, fake, config, app)


@pytest.fixture
def live_server(tmp_path: Path):
    """The product app on a real socket, for behaviour TestClient cannot show (disconnects)."""
    import socket
    import threading

    import uvicorn

    with running_fake_ollama() as (fake, url):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        config = AppConfig.from_environment(
            {}, library_dir=tmp_path / "library", state_dir=tmp_path / "state", temp_dir=tmp_path / "tmp",
            frontend_dist=tmp_path / "dist", ollama_url=url, port=port,
        )
        server = uvicorn.Server(uvicorn.Config(create_app(config), host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        try:
            yield f"http://127.0.0.1:{port}", fake
        finally:
            server.should_exit = True
            thread.join(timeout=15)
