"""Text generation. Credentials never enter user settings or a model URL."""
from __future__ import annotations

import ctypes
import json
import re
import sys
from typing import Any

import httpx

from .db import Database, dumps, loads
from .ollama import OllamaError, valid_model_name

BASE = {
    "OpenAI": "https://api.openai.com/v1",
    "Anthropic": "https://api.anthropic.com/v1",
    "Gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "Groq": "https://api.groq.com/openai/v1",
    "xAI": "https://api.x.ai/v1",
    "OpenRouter": "https://openrouter.ai/api/v1",
}
INVALID = "The provider returned an invalid or incomplete response."


def protect(data: bytes, *, decrypt: bool = False) -> bytes:
    """Windows user DPAPI, no prompts. Bind ciphertext to RAG-PDF with optional entropy."""
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.c_void_p)]

    def blob(raw: bytes) -> Blob:
        return Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw), ctypes.c_void_p))

    crypt = ctypes.windll.crypt32
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    output = Blob()
    if not function(ctypes.byref(blob(data)), None, ctypes.byref(blob(b"RAG-PDF generation")),
                    None, None, 1, ctypes.byref(output)):
        raise OSError("Credential unavailable")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.data))


def check(response: httpx.Response) -> None:
    if response.is_success:
        return
    code, message = {
        401: ("provider_auth", "Check the API key in Settings."),
        403: ("provider_access", "This account does not have access."),
        429: ("provider_limit", "Provider limit reached. Check quota or try later."),
        404: ("provider_model", "Model unavailable. Check the model ID."),
        402: ("provider_credit", "Check your provider balance."),
    }.get(response.status_code, ("provider_error", "Provider request failed. Check the model and request limits."))
    raise OllamaError(code, message)


class Generation:
    """One active cloud selection per engine. Paired engines never load it."""

    def __init__(self, db: Database, local_only: bool):
        self.db = db
        self.local_only = local_only
        self.provider = "Ollama"
        self.model = ""
        self._key = ""
        self.file = db.path.parent / "generation.dpapi"
        self.transport = None
        if local_only:
            return
        with db.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key='generation'").fetchone()
        if row:
            value = loads(row[0], None)
            if isinstance(value, list) and len(value) == 2 and value[0] in tuple(BASE) and valid_model_name(value[1]):
                self.provider, self.model = value
                if sys.platform == "win32" and self.file.is_file():
                    try:
                        provider, key = json.loads(protect(self.file.read_bytes(), decrypt=True))
                        if provider == self.provider:
                            self._key = key
                    except (OSError, ValueError, TypeError):
                        pass  # Keep the selection, require a replacement key.

    @property
    def reference(self) -> str | None:
        return None if self.provider == "Ollama" else f"{self.provider} Â· {self.model}"

    def public(self):
        return {"provider": self.provider, "model": self.model, "has_key": bool(self._key),
                "persistent": sys.platform == "win32", "providers": [] if self.local_only else list(BASE)}

    def credentials(self, body):
        provider = body.get("provider")
        if self.local_only or provider not in tuple(BASE):
            raise OllamaError("provider_invalid", "Select a provider.")
        key = body.get("key") or (self._key if provider == self.provider else "")
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key):
            raise OllamaError("provider_key", "Enter an API key.")
        return provider, key

    def configure(self, body):
        model = body.get("model")
        if body.get("provider") == "Ollama" and not self.local_only:
            provider, key, model = "Ollama", "", ""
        else:
            provider, key = self.credentials(body)
            if not valid_model_name(model) or key == model:
                raise OllamaError("provider_model", "Enter a model ID.")
        try:
            if key and sys.platform == "win32":
                tmp = self.file.with_suffix(".pending")
                tmp.write_bytes(protect(dumps([provider, key]).encode()))
                tmp.replace(self.file)
            else:
                self.file.unlink(missing_ok=True)
        except OSError:
            raise OllamaError("credential_storage", "Could not update protected credentials.") from None
        with self.db.transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO settings VALUES ('generation',?)", (dumps([provider, model]),))
        self.provider, self.model, self._key = provider, model, key

    def client(self, provider, key):
        headers = ({"x-api-key": key, "anthropic-version": "2023-06-01"} if provider == "Anthropic"
                   else {"Authorization": f"Bearer {key}"})
        return httpx.AsyncClient(base_url=BASE[provider], headers=headers, trust_env=False, follow_redirects=False,
                                 timeout=httpx.Timeout(60, connect=8), transport=self.transport)

    async def discover(self, body):
        provider, key = self.credentials(body)
        models = set()
        params = {}
        try:
            async with self.client(provider, key) as client:
                for _ in range(20):
                    response = await client.get("models", params=params)
                    check(response)
                    page = response.json()
                    for item in page["data"]:
                        if valid_model_name(item["id"]) and item["id"] != key:
                            models.add(item["id"])
                    if not page.get("has_more"):
                        return sorted(models)
                    if provider != "Anthropic" or not valid_model_name(page.get("last_id")):
                        break
                    params = {"after_id": page["last_id"]}
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
            pass
        raise OllamaError("discovery_failed", "Model list unavailable. Enter the model ID manually.")

    async def stream(self, reference, messages, *, options, format=None, **_):
        if not self._key or reference != self.reference:
            raise OllamaError("provider_key", "Check the provider and API key in Settings.")
        if any(m.get("images") for m in messages):
            raise OllamaError("vision_unavailable", "Choose a local figure model.")
        provider = self.provider
        claude = provider == "Anthropic"
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        if format:
            system += "\nReply only with JSON matching this schema:\n" + dumps(format)
        turns = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
        body: dict[str, Any] = {"model": self.model, "stream": True, "messages": turns}
        if claude:
            body["system"] = system
        elif system:
            turns.insert(0, {"role": "system", "content": system})
        limit = "max_completion_tokens" if provider in {"OpenAI", "Groq"} else "max_tokens"
        body[limit] = options["num_predict"]
        if provider not in {"OpenAI", "Anthropic"}:
            body["temperature"] = options["temperature"]
        if provider == "OpenAI":
            body["stream_options"] = {"include_usage": True}
        reason = None
        counts = {}
        size = 0
        try:
            async with self.client(provider, self._key) as client:
                async with client.stream("POST", "messages" if claude else "chat/completions", json=body) as response:
                    check(response)
                    async for line in response.aiter_lines():
                        size += len(line)
                        if size > 4_000_000:
                            break
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        event = {} if data == "[DONE]" else json.loads(data)
                        if "error" in event:
                            break
                        if (claude and event.get("type") == "message_stop") or (not claude and data == "[DONE]"):
                            yield {"done": True, "done_reason": reason, **counts}
                            return
                        usage = event.get("usage") or event.get("message", {}).get("usage") or {}
                        if provider == "Groq":
                            usage = event.get("x_groq", {}).get("usage") or usage
                        for field, alias in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens")):
                            count = usage.get(field, usage.get(alias))
                            if type(count) is int and count >= 0:
                                counts[alias] = count
                        if claude:
                            delta = event.get("delta", {})
                            if delta.get("stop_reason") == "max_tokens":
                                reason = "length"
                            content = delta.get("text") if delta.get("type") == "text_delta" else None
                        else:
                            choices = event.get("choices")
                            if not choices:
                                continue
                            choice = choices[0]
                            if choice.get("finish_reason") == "length":
                                reason = "length"
                            content = choice.get("delta", {}).get("content")
                        if isinstance(content, str) and content:
                            yield {"content": content}
        except httpx.TimeoutException:
            raise OllamaError("provider_timeout", "The provider timed out.") from None
        except (httpx.HTTPError, KeyError, ValueError, AttributeError, TypeError, IndexError):
            pass
        raise OllamaError("provider_interrupted", INVALID)
