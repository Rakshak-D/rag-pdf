"""Passage-only model adapters. Cloud use requires a dedicated selection and key."""
from __future__ import annotations

import hashlib
import json
import threading

import httpx
import numpy as np

from .compact import Compact, MODELS
from .db import dumps, loads
from .generation import Generation, check
from .ollama import ModelInfo, OllamaError

PROBE = "RAG-PDF embedding space verification: satellite, quartz, water."
RECIPE = "passage-v1:title-newline:normalized-f32:chunking-v1"


class Semantic:
    def __init__(self, db, settings, local_only):
        self.db = db
        self.settings = settings
        self.local = {n: Compact(db.path.parent / "encoders", n) for n in MODELS}
        self.cloud = Generation(db, local_only, "embedding")
        self.lock = threading.Lock()
        with db.connect() as conn:
            paused = conn.execute("SELECT value FROM settings WHERE key='cloud.paused'").fetchone()
        self.failure = "Cloud indexing paused. Confirm the provider to resume." if paused else None

    def pause(self, message):
        self.failure = message
        with self.db.transaction() as conn:
            if message:
                conn.execute("INSERT OR REPLACE INTO settings VALUES ('cloud.paused','true')")
            else:
                conn.execute("DELETE FROM settings WHERE key='cloud.paused'")

    @property
    def name(self):
        cloud = self.cloud
        if cloud.reference and cloud.public()["has_key"]:
            return f"cloud:{cloud.provider}:{cloud.model}"
        return None

    def models(self):
        result = [info for encoder in self.local.values() if (info := encoder.info())]
        name = self.name
        if name:
            result.append(ModelInfo(name, 0, self.cloud.provider, "Cloud", "", ("embedding",), None,
                                    self.embedding_digest(name)))
        return result

    def embedding_digest(self, model):
        if model in self.local:
            return self.local[model].embedding_digest(model)
        if model != self.name:
            raise OllamaError("embedding_model_unavailable", "Check the embedding key and model.")
        return hashlib.sha256(f"{model}:{RECIPE}:probe-v1".encode()).hexdigest()

    def _verify(self, model, probe):
        identity = "space.probe." + self.embedding_digest(model)
        with self.db.transaction() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (identity,)).fetchone()
            if row:
                known = np.asarray(loads(row[0], []), dtype=np.float32)
                if known.shape != probe.shape or not np.isfinite(known).all() or np.linalg.norm(probe-known) > 0.005:
                    raise OllamaError("embedding_model_changed", "The provider changed this embedding space.")
            else:
                conn.execute("INSERT INTO settings VALUES (?, ?)", (identity, dumps(probe.tolist())))

    def embed(self, model, inputs, *, keep_alive=""):
        if model in self.local:
            return self.local[model].embed(model, inputs)
        with self.lock:
            settings = self.settings.get()
            if (settings.keyword_only or settings.embedding_model != model or self.failure
                    or not model.startswith("cloud:")):
                raise OllamaError("embedding_paused", "Cloud indexing paused. Check Search settings.")
            cloud = self.cloud
            provider, key = cloud.credentials({"provider": cloud.provider})
            if model != f"cloud:{provider}:{cloud.model}":
                raise OllamaError("embedding_model_changed")
            try:
                with httpx.Client(timeout=45, follow_redirects=False, trust_env=False, transport=cloud.transport) as client:
                    with client.stream("POST", cloud.endpoints[provider] + "/embeddings",
                                       headers={"Authorization": "Bearer " + key},
                                       json={"model": cloud.model, "input": [PROBE, *inputs]}) as response:
                        check(response)
                        raw = bytearray()
                        for chunk in response.iter_bytes(65536):
                            raw.extend(chunk)
                            if len(raw) > 16_000_000:
                                raise ValueError()
                        data = json.loads(raw)
                if data.get("model", cloud.model).removeprefix("models/") != cloud.model.removeprefix("models/"):
                    raise OllamaError("embedding_model_changed")
                # Gemini's compatibility endpoint omits the first protobuf zero.
                if provider == "Gemini" and data["data"]:
                    data["data"][0].setdefault("index", 0)
                if any(type(row["index"]) is not int for row in data["data"]):
                    raise ValueError()
                rows = sorted(data["data"], key=lambda row: row["index"])
                if [row["index"] for row in rows] != list(range(len(inputs)+1)):
                    raise ValueError()
                vectors = np.asarray([row["embedding"] for row in rows], dtype=np.float32)
                if vectors.ndim != 2 or not 0 < vectors.shape[1] <= 16384:
                    raise ValueError()
                norms = np.linalg.norm(vectors, axis=1)
                if not np.isfinite(norms).all() or min(norms) <= 0:
                    raise ValueError()
                self._verify(model, vectors[0] / norms[0])
                return vectors[1:].tolist()
            except OllamaError as exc:
                self.pause(exc.message or "Embedding space unavailable. Check the model.")
                raise
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError):
                self.pause("Embedding request failed. Check the provider and model before resuming.")
                raise OllamaError("embedding_failed", self.failure) from None
