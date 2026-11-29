from __future__ import annotations

from pathlib import Path
import os
import subprocess
import signal
import sys
from types import SimpleNamespace

import pytest

from scripts import start_research_workbench_legacy as start_local_app


def _clear_storage_overrides(monkeypatch) -> None:
    for name in (
        "RAG_WORKBENCH_LOCAL_STATE_DIR",
        "RAG_WORKBENCH_BOOTSTRAP_STATE_DIR",
        "RAG_WORKBENCH_DATA_DIR",
        "RAG_WORKBENCH_BOOTSTRAP_PDF_SOURCE_DIR",
        "RAG_WORKBENCH_INDEX_STORAGE_ROOT",
        "RAG_WORKBENCH_BOOTSTRAP_INDEX_STORAGE_ROOT",
        "RAG_WORKBENCH_ARTIFACT_STORE_DIR",
        "RAG_WORKBENCH_CATALOG_DB_PATH",
        "RAG_WORKBENCH_JOBS_DB_PATH",
        "RAG_WORKBENCH_BUILD_REPORT_PATH",
    ):
        monkeypatch.delenv(name, raising=False)


def test_windows_services_start_in_private_process_groups(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(start_local_app, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    calls = {}

    class Process:
        pass

    def fake_popen(command, **kwargs):
        calls["command"] = command
        calls.update(kwargs)
        return Process()

    monkeypatch.setattr(start_local_app.subprocess, "Popen", fake_popen)
    process = start_local_app._start("ordinary_api", ["python", "-m", "backend.app"], cwd=tmp_path, env={})

    assert isinstance(process, Process)
    assert calls["creationflags"] == subprocess.CREATE_NEW_PROCESS_GROUP


def test_windows_shutdown_sends_ctrl_break_before_waiting(monkeypatch):
    monkeypatch.setattr(start_local_app, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(signal, "CTRL_BREAK_EVENT", 1, raising=False)
    events = []

    class Process:
        returncode = None

        def poll(self):
            return self.returncode

        def send_signal(self, value):
            events.append(("signal", value))

        def terminate(self):
            raise AssertionError("graceful process-group signal should be used")

        def wait(self, timeout):
            events.append(("wait", timeout))
            self.returncode = 0

    process = Process()
    start_local_app._stop_owned([process])

    assert events == [
        ("signal", signal.CTRL_BREAK_EVENT),
        ("wait", 8),
    ]


def test_shutdown_falls_back_to_owned_process_termination_after_timeout(monkeypatch):
    monkeypatch.setattr(start_local_app.os, "name", "posix")
    events = []

    class Process:
        returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            events.append("terminate")

        def wait(self, timeout):
            events.append(("wait", timeout))
            if len([event for event in events if isinstance(event, tuple)]) == 1:
                raise subprocess.TimeoutExpired("owned-child", timeout)
            self.returncode = -9

        def kill(self):
            events.append("kill")

    start_local_app._stop_owned([Process()])
    assert events == ["terminate", ("wait", 8), "kill", ("wait", 5)]


@pytest.mark.skipif(os.name == "nt", reason="OS process termination on Windows is not SIGTERM delivery")
def test_cli_converts_sigterm_into_a_shutdown_request_and_restores_handler(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["start_local_app.py", "--port-offset", "12"])
    previous = signal.getsignal(signal.SIGTERM)

    def fake_main(*, port_offset, should_stop):
        assert port_offset == 12
        assert not should_stop()
        signal.raise_signal(signal.SIGTERM)
        assert should_stop()
        return 0

    monkeypatch.setattr(start_local_app, "main", fake_main)
    assert start_local_app._cli() == 0
    assert signal.getsignal(signal.SIGTERM) == previous


def test_stop_during_startup_cleans_only_the_started_child(tmp_path, monkeypatch):
    frontend = tmp_path / "frontend" / "node_modules" / "vite" / "bin"
    frontend.mkdir(parents=True)
    (frontend / "vite.js").touch()
    monkeypatch.setattr(start_local_app, "__file__", str(tmp_path / "scripts" / "start_local_app.py"))
    monkeypatch.setattr(start_local_app, "_check_ports", lambda _ports: None)
    monkeypatch.setattr(start_local_app, "_runtime_environment", dict)
    monkeypatch.setattr(start_local_app.shutil, "which", lambda _name: "node")
    started = []
    cleaned = []

    def start_child(name, _args, **_kwargs):
        started.append(name)
        return object()

    monkeypatch.setattr(start_local_app, "_start", start_child)
    monkeypatch.setattr(start_local_app, "_stop_owned", cleaned.extend)
    assert start_local_app.main(should_stop=lambda: bool(started)) == 0
    assert started == ["ordinary_api"]
    assert len(cleaned) == 1


def test_launcher_generates_distinct_server_credentials_and_preserves_configured_roots(tmp_path: Path, monkeypatch):
    _clear_storage_overrides(monkeypatch)
    source = tmp_path / "pdf-source"
    storage = tmp_path / "index-storage"
    state = tmp_path / "local-state"
    source.mkdir()
    storage.mkdir()
    monkeypatch.setenv("RAG_WORKBENCH_DATA_DIR", str(source))
    monkeypatch.setenv("RAG_WORKBENCH_INDEX_STORAGE_ROOT", str(storage))
    monkeypatch.setenv("RAG_WORKBENCH_LOCAL_STATE_DIR", str(state))
    monkeypatch.setenv("RAG_WORKBENCH_API_TOKEN", "old-ordinary-token")
    monkeypatch.setenv("RAG_WORKBENCH_BOOTSTRAP_API_TOKEN", "old-bootstrap-token")

    env = start_local_app._runtime_environment()
    assert env["RAG_WORKBENCH_DATA_DIR"] == str(source)
    assert env["RAG_WORKBENCH_BOOTSTRAP_PDF_SOURCE_DIR"] == str(source)
    assert env["RAG_WORKBENCH_INDEX_STORAGE_ROOT"] == str(storage)
    assert env["RAG_WORKBENCH_BOOTSTRAP_INDEX_STORAGE_ROOT"] == str(storage)
    assert env["RAG_WORKBENCH_API_TOKEN"] != "old-ordinary-token"
    assert env["RAG_WORKBENCH_BOOTSTRAP_API_TOKEN"] != "old-bootstrap-token"
    assert env["RAG_WORKBENCH_API_TOKEN"] != env["RAG_WORKBENCH_BOOTSTRAP_API_TOKEN"]
    assert env["RAG_LOCAL_ORDINARY_TOKEN"] == env["RAG_WORKBENCH_API_TOKEN"]
    assert env["RAG_LOCAL_BOOTSTRAP_TOKEN"] == env["RAG_WORKBENCH_BOOTSTRAP_API_TOKEN"]
    assert env["RAG_LOCAL_GATEWAY_HOST"] == "127.0.0.1"
    assert (state / "bootstrap" / "bootstrap-jobs.sqlite3").parent.is_dir()

    ordinary = start_local_app._ordinary_environment(env)
    bootstrap = start_local_app._bootstrap_environment(env)
    gateway = start_local_app._gateway_environment(env)
    assert ordinary["RAG_WORKBENCH_API_TOKEN"] == env["RAG_WORKBENCH_API_TOKEN"]
    assert "RAG_WORKBENCH_BOOTSTRAP_API_TOKEN" not in ordinary
    assert "RAG_LOCAL_BOOTSTRAP_TOKEN" not in ordinary
    assert bootstrap["RAG_WORKBENCH_BOOTSTRAP_API_TOKEN"] == env["RAG_WORKBENCH_BOOTSTRAP_API_TOKEN"]
    assert "RAG_WORKBENCH_API_TOKEN" not in bootstrap
    assert "RAG_LOCAL_ORDINARY_TOKEN" not in bootstrap
    assert gateway["RAG_LOCAL_ORDINARY_TOKEN"] == env["RAG_WORKBENCH_API_TOKEN"]
    assert gateway["RAG_LOCAL_BOOTSTRAP_TOKEN"] == env["RAG_WORKBENCH_BOOTSTRAP_API_TOKEN"]
    assert "RAG_WORKBENCH_API_TOKEN" not in gateway
    assert "RAG_WORKBENCH_BOOTSTRAP_API_TOKEN" not in gateway


def test_launcher_defaults_runtime_and_cache_paths_to_the_checkout(tmp_path: Path, monkeypatch):
    _clear_storage_overrides(monkeypatch)
    monkeypatch.setattr(start_local_app, "__file__", str(tmp_path / "scripts" / "start_local_app.py"))
    for name in (
        "LOCALAPPDATA",
        "XDG_STATE_HOME",
        "RAG_WORKBENCH_LOCAL_STATE_DIR",
        "RAG_WORKBENCH_BOOTSTRAP_STATE_DIR",
        "RAG_WORKBENCH_DATA_DIR",
        "RAG_WORKBENCH_BOOTSTRAP_PDF_SOURCE_DIR",
        "RAG_WORKBENCH_INDEX_STORAGE_ROOT",
        "RAG_WORKBENCH_BOOTSTRAP_INDEX_STORAGE_ROOT",
        "RAG_WORKBENCH_ARTIFACT_STORE_DIR",
        "RAG_WORKBENCH_CATALOG_DB_PATH",
        "RAG_WORKBENCH_JOBS_DB_PATH",
        "HF_HOME",
        "HF_HUB_CACHE",
        "HF_ASSETS_CACHE",
        "TRANSFORMERS_CACHE",
        "SENTENCE_TRANSFORMERS_HOME",
        "TORCH_HOME",
        "XDG_CACHE_HOME",
        "PIP_CACHE_DIR",
        "npm_config_cache",
        "TIKTOKEN_CACHE_DIR",
        "PLAYWRIGHT_BROWSERS_PATH",
        "TEMP",
        "TMP",
        "TMPDIR",
    ):
        monkeypatch.delenv(name, raising=False)

    env = start_local_app._runtime_environment()

    assert env["RAG_WORKBENCH_LOCAL_STATE_DIR"] == str(tmp_path / ".local-state")
    assert env["RAG_WORKBENCH_DATA_DIR"] == str(tmp_path / "data" / "library")
    assert env["RAG_WORKBENCH_INDEX_STORAGE_ROOT"] == str(tmp_path / "data" / "indexes")
    assert env["RAG_WORKBENCH_ARTIFACT_STORE_DIR"] == str(tmp_path / ".local-state" / "artifacts")
    assert env["RAG_WORKBENCH_CATALOG_DB_PATH"] == str(tmp_path / ".local-state" / "catalog.sqlite3")
    assert env["RAG_WORKBENCH_JOBS_DB_PATH"] == str(tmp_path / ".local-state" / "jobs.sqlite3")
    assert env["RAG_WORKBENCH_BOOTSTRAP_STATE_DIR"] == str(tmp_path / ".local-state" / "bootstrap")
    assert env["HF_HOME"] == str(tmp_path / ".local-cache" / "huggingface")
    assert env["TORCH_HOME"] == str(tmp_path / ".local-cache" / "torch")
    assert env["SENTENCE_TRANSFORMERS_HOME"] == str(tmp_path / ".local-cache" / "sentence-transformers")
    assert env["PIP_CACHE_DIR"] == str(tmp_path / ".local-cache" / "pip")
    assert env["npm_config_cache"] == str(tmp_path / ".local-cache" / "npm")
    assert env["TIKTOKEN_CACHE_DIR"] == str(tmp_path / ".local-cache" / "tiktoken")
    assert env["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "frontend" / ".playwright")
    assert env["TEMP"] == env["TMP"] == env["TMPDIR"] == str(tmp_path / ".local-temp")
    for path in (
        tmp_path / ".local-state",
        tmp_path / ".local-cache",
        tmp_path / ".local-temp",
        tmp_path / "data" / "library",
        tmp_path / "data" / "indexes",
    ):
        assert path.is_dir()


def test_vite_environment_contains_no_credentials_or_user_vite_variables():
    runtime = {
        "PATH": "C:\\Node",
        "RAG_WORKBENCH_API_TOKEN": "ordinary-secret",
        "RAG_WORKBENCH_BOOTSTRAP_API_TOKEN": "bootstrap-secret",
        "RAG_LOCAL_ORDINARY_TOKEN": "ordinary-secret",
        "VITE_OTHER_SECRET": "must-not-pass",
        "SystemRoot": "C:\\Windows",
    }
    env = start_local_app._vite_environment(runtime)
    assert env["VITE_RAG_LOCAL_GATEWAY"] == "true"
    assert env["PATH"] == "C:\\Node"
    assert env["RAG_WORKBENCH_LOCAL_GATEWAY_TARGET"] == "http://127.0.0.1:8020"
    assert all("TOKEN" not in key.upper() for key in env)
    assert "VITE_OTHER_SECRET" not in env
    assert "ordinary-secret" not in repr(env)
    assert "bootstrap-secret" not in repr(env)


def test_launcher_refuses_missing_or_overlapping_roots_without_creating_them(tmp_path: Path, monkeypatch):
    _clear_storage_overrides(monkeypatch)
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setenv("RAG_WORKBENCH_DATA_DIR", str(source))
    monkeypatch.setenv("RAG_WORKBENCH_INDEX_STORAGE_ROOT", str(source / "indexes"))
    monkeypatch.setenv("RAG_WORKBENCH_LOCAL_STATE_DIR", str(tmp_path / "state"))
    with pytest.raises(start_local_app.StartupError, match="local_storage_paths_overlap"):
        start_local_app._runtime_environment()
    assert not (source / "indexes").exists()


def test_launcher_refuses_state_root_nested_with_source(tmp_path: Path, monkeypatch):
    _clear_storage_overrides(monkeypatch)
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setenv("RAG_WORKBENCH_DATA_DIR", str(source))
    monkeypatch.setenv("RAG_WORKBENCH_INDEX_STORAGE_ROOT", str(tmp_path / "indexes"))
    monkeypatch.setenv("RAG_WORKBENCH_LOCAL_STATE_DIR", str(source / "state"))
    with pytest.raises(start_local_app.StartupError, match="local_storage_paths_overlap"):
        start_local_app._runtime_environment()


def test_readiness_failure_identifies_only_the_local_service_role(monkeypatch):
    class ExitedProcess:
        @staticmethod
        def poll():
            return 17

    with pytest.raises(start_local_app.StartupError) as error:
        start_local_app._wait_http("ordinary_api", ExitedProcess(), "http://127.0.0.1:8000/health", expected=200)
    assert error.value.code == "ordinary_api_exited_before_ready"
    assert "127.0.0.1" not in str(error.value)


def test_readiness_timeout_identifies_only_the_local_service_role(monkeypatch):
    clock = iter([0, 0, 31])
    monkeypatch.setattr(start_local_app.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(start_local_app.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(start_local_app, "_request", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("private path")))

    class RunningProcess:
        @staticmethod
        def poll():
            return None

    with pytest.raises(start_local_app.StartupError) as error:
        start_local_app._wait_http("bootstrap_api", RunningProcess(), "http://127.0.0.1:8010/health", expected=200)
    assert error.value.code == "bootstrap_api_readiness_timeout"
    assert "private path" not in str(error.value)


@pytest.mark.parametrize("offset,expected", [(0, (5173,8000,8010,8020)), (100,(5273,8100,8110,8120))])
def test_port_offset_preserves_distinct_loopback_service_ports(offset, expected):
    assert start_local_app._port_values(offset) == expected


@pytest.mark.parametrize("offset", [-1, 10001, True, "100"])
def test_invalid_port_offset_is_rejected(offset):
    with pytest.raises(start_local_app.StartupError, match="local_port_offset_invalid"):
        start_local_app._port_values(offset)


def test_port_collision_is_rejected_without_starting_children():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if start_local_app.os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0)); listener.listen()
        with pytest.raises(start_local_app.StartupError, match="local_ports_in_use"):
            start_local_app._check_ports((listener.getsockname()[1],))


def test_loopback_readiness_works_with_system_proxy(monkeypatch):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ready")

    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    with HTTPServer(("127.0.0.1", 0), Health) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/health"
            assert start_local_app._request(url) == (200, "ready")
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.skipif(start_local_app.os.name == "nt", reason="POSIX TCP restart semantics")
def test_port_probe_allows_restart_after_server_active_close():
    import socket

    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        address = listener.getsockname()
        with socket.create_connection(address, timeout=2) as client:
            connection, _ = listener.accept()
            connection.close()
            assert client.recv(1) == b""
    start_local_app._check_ports((address[1],))
