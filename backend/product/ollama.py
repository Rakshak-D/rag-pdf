"""Client for the local Ollama service.

Every call has bounded connect/read timeouts. Chat is streamed: closing the
stream (user pressed Stop, browser disconnected, deadline passed) closes the
HTTP connection, and Ollama stops generating for a request whose connection is
gone. Ollama itself decides GPU/CPU placement and unloads idle models, so this
process never holds model weights.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
import json
import re
import threading
import time
from typing import Any

import httpx

from .runtime import Runtime


_MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,159}$")
_SIZE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMBT])\s*$", re.IGNORECASE)
_UNITS = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


class OllamaError(RuntimeError):
    """A failure talking to Ollama with a stable code and a user-safe message."""

    def __init__(self, code: str, message: str = "", status: int | None = None) -> None:
        self.code = code
        self.message = message
        self.status = status
        super().__init__(code)


def valid_model_name(value: object) -> bool:
    return isinstance(value, str) and bool(_MODEL_NAME.fullmatch(value))


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size_bytes: int
    family: str
    parameter_size: str
    quantization: str
    capabilities: tuple[str, ...]
    context_length: int | None
    digest: str | None = None

    @property
    def can_chat(self) -> bool:
        return "completion" in self.capabilities

    @property
    def can_embed(self) -> bool:
        return "embedding" in self.capabilities

    @property
    def parameters(self) -> float:
        match = _SIZE.match(self.parameter_size or "")
        return float(match.group(1)) * _UNITS[match.group(2).upper()] if match else 0.0

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "size_bytes": self.size_bytes,
            "family": self.family,
            "parameter_size": self.parameter_size,
            "quantization": self.quantization,
            "capabilities": list(self.capabilities),
            "context_length": self.context_length,
        }


def _error_from_response(response: httpx.Response, body: bytes | None = None) -> OllamaError:
    text = ""
    try:
        payload = json.loads(body if body is not None else response.content)
        text = str(payload.get("error", "")) if isinstance(payload, dict) else ""
    except (ValueError, httpx.ResponseNotRead):
        text = ""
    return classify_error_text(text, response.status_code)


def classify_error_text(text: str, status: int | None = None) -> OllamaError:
    lowered = text.lower()
    if "not found" in lowered or status == 404:
        return OllamaError("model_not_installed", "The model is not installed in Ollama.", status)
    if "memory" in lowered or "out of memory" in lowered or "cuda error" in lowered:
        return OllamaError(
            "insufficient_memory",
            "Ollama could not load the model because there is not enough free memory. "
            "Close other applications or choose a smaller model in Settings.",
            status,
        )
    if "does not support" in lowered and "embed" in lowered:
        return OllamaError("model_cannot_embed", "This model cannot create embeddings.", status)
    if "does not support" in lowered:
        return OllamaError("model_cannot_chat", "This model does not support chat.", status)
    safe = re.sub(r"[A-Za-z]:\\[^\s]+|/[^\s]+/[^\s]+", "[path]", text)[:300]
    return OllamaError("model_error", safe or "Ollama returned an error.", status)


def _digest(entry: Mapping[str, Any]) -> str | None:
    value = entry.get("digest")
    if isinstance(value, str) and re.fullmatch(r"(?:sha256:)?[0-9a-fA-F]{64}", value):
        return value.lower().removeprefix("sha256:")
    return None


def _model_from(entry: Mapping[str, Any], capabilities: Iterable[str] | None = None) -> ModelInfo | None:
    name = entry.get("model") or entry.get("name")
    if not valid_model_name(name):
        return None
    details = entry.get("details") if isinstance(entry.get("details"), Mapping) else {}
    caps = entry.get("capabilities") if capabilities is None else capabilities
    caps_tuple = tuple(str(c) for c in caps) if isinstance(caps, (list, tuple)) else ()
    context = details.get("context_length") if isinstance(details, Mapping) else None
    return ModelInfo(
        name=str(name),
        size_bytes=int(entry.get("size") or 0),
        family=str(details.get("family") or ""),
        parameter_size=str(details.get("parameter_size") or ""),
        quantization=str(details.get("quantization_level") or ""),
        capabilities=caps_tuple,
        context_length=int(context) if isinstance(context, int) else None,
        digest=_digest(entry),
    )


# Retrieval prompt conventions documented by the model publishers.
_EMBED_PROMPTS: tuple[tuple[str, str, str], ...] = (
    ("nomic-embed", "search_document: ", "search_query: "),
    ("embeddinggemma", "title: none | text: ", "task: search result | query: "),
    ("mxbai-embed", "", "Represent this sentence for searching relevant passages: "),
    ("snowflake-arctic-embed", "", "Represent this sentence for searching relevant passages: "),
    ("onnx:bge-small", "", "Represent this sentence for searching relevant passages: "),
    ("bge-large", "", "Represent this sentence for searching relevant passages: "),
)


def embedding_prefixes(model: str) -> tuple[str, str]:
    if model.startswith("cloud:"):
        return "", ""
    lowered = model.lower()
    for marker, document_prefix, query_prefix in _EMBED_PROMPTS:
        if marker in lowered:
            return document_prefix, query_prefix
    return "", ""


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise OllamaError("model_error", "Ollama sent an unreadable response.") from exc


class OllamaClient:
    CATALOG_SECONDS = 1.0
    DETAILS_SECONDS = 30.0

    def __init__(self, base_url: str, *, transport: httpx.BaseTransport | None = None,
                 async_transport: httpx.AsyncBaseTransport | None = None, local_only: bool = False) -> None:
        self.local_only = local_only
        self.base_url = base_url.rstrip("/")
        self.runtime = Runtime(self.base_url, local_only)
        self._async_transport = async_transport
        self._sync = httpx.Client(base_url=self.base_url, transport=transport, trust_env=False)
        self._metadata = threading.Lock()
        self._descriptions = threading.Lock()
        self._catalog: tuple[float, list] = (0, [])
        self._version: tuple[float, str] = (0, "")
        self._details: dict[tuple[str, str], tuple[float, tuple[str, ...], list]] = {}

    def close(self) -> None:
        self.runtime.close()
        self._sync.close()

    def _forget_metadata(self) -> None:
        self._catalog = (0, [])
        self._version = (0, "")
        # An in-flight description may finish against the old catalog. Its
        # result stays in the detached cache and cannot repopulate the new one.
        self._details = {}

    def invalidate_metadata(self) -> None:
        with self._metadata:
            self._forget_metadata()

    @staticmethod
    def _timeout(read: float) -> httpx.Timeout:
        return httpx.Timeout(connect=4.0, read=read, write=30.0, pool=10.0)

    @asynccontextmanager
    async def _managed_client(self, read: float):
        with self.runtime.using():
            async with self._async_client(read=read) as client:
                yield client

    def _async_client(self, read: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, transport=self._async_transport, trust_env=False,
                                 timeout=httpx.Timeout(connect=4.0, read=read, write=30.0, pool=10.0))

    def _get(self, path: str, read: float = 10.0) -> Any:
        try:
            with self.runtime.using():
                response = self._sync.get(path, timeout=self._timeout(read))
        except httpx.TimeoutException as exc:
            raise OllamaError("ollama_timeout", "Ollama did not respond in time.") from exc
        except httpx.HTTPError as exc:
            raise OllamaError("ollama_unreachable", "Ollama is not running or cannot be reached.") from exc
        if response.status_code >= 400:
            raise _error_from_response(response)
        return _json(response)

    def _post(self, path: str, body: dict[str, Any], read: float) -> Any:
        try:
            with self.runtime.using():
                response = self._sync.post(path, json=body, timeout=self._timeout(read))
        except httpx.TimeoutException as exc:
            raise OllamaError("ollama_timeout", "Ollama did not respond in time.") from exc
        except httpx.HTTPError as exc:
            raise OllamaError("ollama_unreachable", "Ollama is not running or cannot be reached.") from exc
        if response.status_code >= 400:
            raise _error_from_response(response)
        return _json(response)

    def version(self, *, fresh: bool = False) -> str:
        with self._metadata:
            expires, version = self._version
            if not fresh and time.monotonic() < expires:
                return version
            try:
                payload = self._get("/api/version", read=4.0)
            except OllamaError:
                self._forget_metadata()
                raise
            current = str(payload.get("version", "")) if isinstance(payload, dict) else ""
            if version and current != version:
                self._forget_metadata()
            self._version = (time.monotonic() + self.CATALOG_SECONDS, current)
            return current

    def thinking_values(self, model: ModelInfo) -> list:
        """The ``think`` values this model accepts, as Ollama reports them; empty if it cannot think."""
        if "thinking" not in model.capabilities:
            return []
        return list(self._model_details(model)[1]) or [False, True]

    def _model_details(self, model: ModelInfo) -> tuple[tuple[str, ...], list]:
        key = (model.name, model.digest) if model.digest else None
        with self._descriptions:
            details = self._details
            known = details.get(key) if key is not None else None
            if known is not None and time.monotonic() < known[0]:
                return known[1], known[2]
            try:
                shown = self._post("/api/show", {"model": model.name}, read=15.0)
            except OllamaError:
                return (), []
            if not isinstance(shown, dict):
                return (), []
            caps = shown.get("capabilities")
            capabilities = tuple(str(cap) for cap in caps) if isinstance(caps, list) else ()
            thinking = shown.get("thinking")
            raw = thinking.get("values") if isinstance(thinking, dict) else None
            values = [v for v in raw if isinstance(v, (bool, str))][:8] if isinstance(raw, list) else []
            if key is not None:
                if len(details) >= 256:
                    details.clear()
                details[key] = (time.monotonic() + self.DETAILS_SECONDS, capabilities, values)
            return capabilities, values

    def list_models(self, *, fresh: bool = False) -> list[ModelInfo]:
        with self._metadata:
            entries = self._tags(fresh=fresh)
        models: list[ModelInfo] = []
        for entry in entries[:256]:
            if not isinstance(entry, Mapping):
                continue
            info = _model_from(entry)
            if info is None:
                continue
            if not info.capabilities:
                caps, _ = self._model_details(info)
                info = _model_from(entry, caps) or info
            models.append(info)
        return models

    def _tags(self, *, fresh: bool) -> list:
        expires, entries = self._catalog
        if not fresh and time.monotonic() < expires:
            return entries
        try:
            payload = self._get("/api/tags")
        except OllamaError:
            self._forget_metadata()
            raise
        entries = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(entries, list):
            self._forget_metadata()
            raise OllamaError("model_error", "Ollama returned an invalid model catalog.")
        self._catalog = (time.monotonic() + self.CATALOG_SECONDS, entries)
        return entries

    def embedding_digest(self, model: str) -> str:
        # A vector identity check must issue a request after the embedding operation.
        with self._metadata:
            entries = self._tags(fresh=True)
        for entry in entries:
            if isinstance(entry, dict) and (entry.get("model") or entry.get("name")) == model:
                if digest := _digest(entry):
                    return digest
        raise OllamaError("embedding_model_unavailable", "The embedding model has no usable manifest digest.")

    def embed(self, model: str, inputs: list[str], *, keep_alive: str = "2m") -> list[list[float]]:
        return self._embed(model, inputs, keep_alive)

    def embed_images(self, model: str, images: list[str], *, keep_alive: str = "2m") -> list[list[float]]:
        """Each base64 image is one input: ``{"image": …}``, the media form of ``/api/embed``."""
        return self._embed(model, [{"image": image} for image in images], keep_alive)

    def _require_local(self, model: str) -> None:
        """Check the current tag before submitting private input to a paired engine."""
        info = self._post("/api/show", {"model": model}, read=15.0)
        metadata = info.get("model_info") if isinstance(info, dict) else None
        if (not isinstance(metadata, dict) or not metadata.get("general.architecture")
                or info.get("remote_host") or info.get("remote_model") or "cloud" in model.lower()):
            raise OllamaError("model_error", "Pairing requires a locally installed Ollama model.")

    def _embed(self, model: str, inputs: list[Any], keep_alive: str) -> list[list[float]]:
        if not inputs:
            return []
        if self.local_only:
            self._require_local(model)
        payload = self._post("/api/embed", {"model": model, "input": inputs, "keep_alive": keep_alive, "truncate": True}, read=45.0)
        vectors = payload.get("embeddings") if isinstance(payload, dict) else None
        if not isinstance(vectors, list) or len(vectors) != len(inputs):
            raise OllamaError("embedding_invalid", "Ollama returned an unexpected embedding response.")
        return vectors

    async def chat_stream(self, model: str, messages: list[dict[str, Any]], *, options: dict[str, Any],
                          keep_alive: str, think: bool | str | None,
                          format: dict[str, Any] | None = None) -> AsyncIterator[dict[str, Any]]:
        """Yield ``{"thinking": str}`` and ``{"content": str}`` deltas, then one ``{"done": True, ...}`` summary.

        ``format`` is a JSON schema the reply must follow (Ollama structured outputs).
        """
        if self.local_only:
            await asyncio.to_thread(self._require_local, model)
        body: dict[str, Any] = {"model": model, "messages": messages, "stream": True,
                                "keep_alive": keep_alive, "options": options}
        if format is not None:
            body["format"] = format
        if think is not None:
            body["think"] = think
        try:
            async with self._managed_client(300.0) as client:
                async with client.stream("POST", "/api/chat", json=body) as response:
                    if response.status_code >= 400:
                        raise _error_from_response(response, await response.aread())
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line)
                        except ValueError as exc:
                            raise OllamaError("model_error", "Ollama sent an unreadable response.") from exc
                        if "error" in event:
                            raise classify_error_text(str(event["error"]))
                        message = event.get("message") or {}
                        thinking = message.get("thinking") or ""
                        if thinking:
                            yield {"thinking": thinking}
                        content = message.get("content") or ""
                        if content:
                            yield {"content": content}
                        if event.get("done"):
                            yield {"done": True, "done_reason": event.get("done_reason"),
                                   "eval_count": event.get("eval_count"), "prompt_eval_count": event.get("prompt_eval_count")}
                            return
            raise OllamaError("model_error", "Ollama ended the response before completing the answer.")
        except httpx.TimeoutException as exc:
            raise OllamaError("generation_timeout", "The model stopped responding.") from exc
        except httpx.HTTPError as exc:
            raise OllamaError("ollama_unreachable", "Ollama is not running or cannot be reached.") from exc

    async def pull_stream(self, model: str) -> AsyncIterator[dict[str, Any]]:
        try:
            async with self._managed_client(600.0) as client:
                async with client.stream("POST", "/api/pull", json={"model": model, "stream": True}) as response:
                    if response.status_code >= 400:
                        raise _error_from_response(response, await response.aread())
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line)
                        except ValueError as exc:
                            raise OllamaError("model_error", "Ollama sent an unreadable response.") from exc
                        if "error" in event:
                            raise classify_error_text(str(event["error"]))
                        yield {key: event.get(key) for key in ("status", "total", "completed") if key in event}
        except httpx.TimeoutException as exc:
            raise OllamaError("ollama_timeout", "The download stalled.") from exc
        except httpx.HTTPError as exc:
            raise OllamaError("ollama_unreachable", "Ollama is not running or cannot be reached.") from exc
