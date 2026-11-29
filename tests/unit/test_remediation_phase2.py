"""Regressions for the recovery and diagnostic paths."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import threading

import pytest

from backend.services.job_manager import ExperimentJobManager
from scripts import chroma_version_compatibility_probe as probe


@pytest.mark.parametrize("role", ["writer", "reader"])
def test_probe_preserves_original_error_and_diagnostics(tmp_path, monkeypatch, role):
    monkeypatch.setattr(probe, "_install_external_network_guard", lambda: None)
    worker = getattr(probe, "_" + role)
    args = (tmp_path, Path.cwd(), "deliberate-version-mismatch")
    if role == "reader":
        args += ("a" * 64,)
    with pytest.raises(RuntimeError, match="unexpected Chroma version"):
        worker(*args)
    result = json.loads((tmp_path / f"{role}-result.json").read_text())
    assert result["status"] == "failed"
    assert result["stage"] == "worker_started"
    events = [json.loads(line) for line in (tmp_path / f"{role}-events.jsonl").read_text().splitlines()]
    assert events[-1]["stage"] == "worker_failed"
    assert events[-1]["failed_stage"] == "worker_started"


def test_queue_write_retries_transient_sqlite_lock():
    manager = object.__new__(ExperimentJobManager)
    manager._stop = threading.Event()
    attempts = []

    def write():
        attempts.append(1)
        if len(attempts) == 1:
            raise sqlite3.OperationalError("database is locked")
        return "persisted"

    assert manager._retry_queue_write(write) == "persisted"
    assert len(attempts) == 2


def test_queue_write_propagates_permanent_error_without_retrying():
    manager = object.__new__(ExperimentJobManager)
    manager._stop = threading.Event()
    attempts = []

    def write():
        attempts.append(1)
        raise sqlite3.OperationalError("no such table")

    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        manager._retry_queue_write(write)
    assert len(attempts) == 1


def test_deadline_cancels_pending_upstream_coroutine(monkeypatch):
    import asyncio
    import httpx
    from backend.engine.generation import _DeadlineOllamaClient

    cancelled = threading.Event()

    async def stalled(*args):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()

    client = _DeadlineOllamaClient("http://127.0.0.1:11434", budget_seconds=0.1)
    monkeypatch.setattr(client, "_query", stalled)
    with pytest.raises(httpx.ReadTimeout):
        client.chat(model="fixture")
    assert cancelled.is_set()
    assert client.remaining() == 0


def test_canonical_benchmark_is_fresh_and_corrects_source_attribution():
    from notebooks.research_benchmark import BENCHMARK_VERSION, load_research_benchmark

    cases = load_research_benchmark()
    assert BENCHMARK_VERSION == "3"
    assert [case["id"] for case in cases] == list(range(1, 21))
    assert "subsequent drill sample, not to John Klein" in cases[18]["ground_truth_answer"]
    assert "does not count six servicing missions" in cases[19]["ground_truth_answer"]
    cases[0]["question"] = "changed"
    assert load_research_benchmark()[0]["question"] != "changed"


def test_openclip_uses_the_inference_transform(monkeypatch):
    import sys
    from types import SimpleNamespace
    from backend.embeddings.image import _default_loader

    model = SimpleNamespace()
    model.to = lambda device: model
    calls = []
    model.eval = lambda: calls.append("eval")
    training = object()
    inference = lambda image: ("inference", image)
    monkeypatch.setitem(sys.modules, "open_clip", SimpleNamespace(
        create_model_and_transforms=lambda **kwargs: (model, training, inference),
        get_tokenizer=lambda name: object(),
        get_model_config=lambda name: {"embed_dim": 2},
    ))
    components = _default_loader("fixture", "fixture", "cpu")
    assert components.preprocess is inference
    assert components.preprocess("same pixels") == components.preprocess("same pixels")
    assert calls == ["eval"]


def test_decoder_crash_does_not_fall_back_to_the_parent_process(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from backend.config import ResolvedRunConfig
    from backend.engine import ingestion

    calls = []

    def failed_decoder(*args, **kwargs):
        calls.append(args[0])
        assert "RAG_WORKBENCH_API_TOKEN" not in kwargs["env"]
        return SimpleNamespace(returncode=9)

    monkeypatch.setenv("RAG_WORKBENCH_API_TOKEN", "fixture-token")
    monkeypatch.setattr(ingestion.subprocess, "run", failed_decoder)
    with pytest.raises(RuntimeError, match="PDF decoder worker failed"):
        ingestion._extract_in_worker(ResolvedRunConfig(), tmp_path, tmp_path, "a" * 64, None)
    assert len(calls) == 1
