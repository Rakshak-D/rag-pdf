"""Manage only an Ollama process spawned here. Never adopt a listener."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import threading
import time


class RuntimeErrorState(Exception):
    pass


class Runtime:
    def __init__(self, url: str, local_only: bool):
        self.enabled = os.name == "nt" and not local_only and url == "http://127.0.0.1:11434"
        self.executable = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
        self.lock = threading.Lock()
        self.child = None
        self.active = 0
        self.started_at = 0.0
        self.closed = False

    @contextmanager
    def using(self):
        with self.lock:
            self.active += 1
        try:
            yield
        finally:
            with self.lock:
                self.active -= 1
                if self.closed and not self.active:
                    self._stop()

    def _owned(self):
        return self.child is not None and self.child.poll() is None

    def status(self, reachable):
        if not self.enabled:
            return None
        with self.lock:
            if self._owned():
                if reachable:
                    return "managed"
                return "starting" if time.monotonic() - self.started_at < 20 else "unhealthy"
            if reachable:
                return "external"
            return "stopped" if self.executable.is_file() else "missing"

    def start(self):
        with self.lock:
            if (not self.enabled or self.closed or self._owned() or not self.executable.is_absolute()
                    or not self.executable.is_file()):
                raise RuntimeErrorState("Cannot start Ollama here.")
            try:
                with socket.socket() as probe:
                    probe.bind(("127.0.0.1", 11434))
            except OSError:
                raise RuntimeErrorState("Port 11434 is already in use.") from None
            env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"}
            env.pop("OLLAMA_ORIGINS", None)
            for name in list(env):
                if name.upper().endswith(("_API_KEY", "_TOKEN", "_SECRET")):
                    env.pop(name)
            self.child = subprocess.Popen([str(self.executable), "serve"], env=env, cwd=self.executable.parent,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            self.started_at = time.monotonic()

    def _stop(self):
        if self._owned():
            self.child.terminate()
            self.child.wait(timeout=5)
        self.child = None

    def stop(self):
        with self.lock:
            if not self._owned():
                raise RuntimeErrorState("Only Ollama started here can be stopped.")
            if self.active:
                raise RuntimeErrorState("Ollama is busy. Wait for the current task to finish.")
            self._stop()

    def close(self):
        with self.lock:
            self.closed = True
            if not self.active:
                self._stop()
