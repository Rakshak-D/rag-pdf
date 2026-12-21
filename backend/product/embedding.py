"""Identity and validation shared by product embedding consumers."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np

from .db import Database, dumps, loads, now
from .ollama import ModelInfo, OllamaError, embedding_prefixes
from .providers import EmbeddingBackend, unit_rows
from .settings import pick_embedding_model


ACTIVE_MODEL = "index.active_model"
#: The picture index retrieval may use: {"model", "digest", "key"}; absent when there is none.
ACTIVE_VISUAL = "index.visual"

# Recipes name what is fed to a model. Changing one makes its vectors a different space.
PASSAGE_RECIPE = "passage-title-v1"
CAPTION_RECIPE = "figure-caption-v1"
#: A figure is embedded as its page region rendered with its longer side at ``CROP_SIDE`` pixels
#: (docs/product/MULTIMODAL-REPORT.md, "Crop resolution"), PNG, outline applied.
IMAGE_RECIPE = "figure-pixels-region-v1"
CROP_SIDE = 512


def active_model(db: Database, models: list[ModelInfo], desired: str | None) -> str | None:
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (ACTIVE_MODEL,)).fetchone()
    active = loads(row["value"], None) if row else None
    if active and active.startswith("cloud:") and desired != active:
        return pick_embedding_model(models, desired)
    return (pick_embedding_model(models, active) if active else None) or pick_embedding_model(models, desired)


def build_key(model: str, digest: str, recipe: str) -> str:
    config = (model, digest, recipe, embedding_prefixes(model), "normalized-f32", "truncate")
    if recipe == IMAGE_RECIPE:
        config += (CROP_SIDE,)
    return hashlib.sha256(json.dumps(config).encode()).hexdigest()


def register_space(conn: Any, key: str, modality: str, model: str, digest: str, recipe: str) -> None:
    """Record what the space ``<fingerprint>:<dimensions>`` is made of, once."""
    document_prefix, query_prefix = embedding_prefixes(model)
    settings: dict[str, Any] = {"normalization": "l2-float32", "document_prefix": document_prefix,
                                "query_prefix": query_prefix, "truncate": True}
    if recipe == IMAGE_RECIPE:
        settings = {"normalization": "l2-float32", "document_prefix": "", "query_prefix": query_prefix,
                    "preprocessing": {"region_long_side": CROP_SIDE, "format": "png", "outline": "masked"}}
    conn.execute("INSERT OR IGNORE INTO embedding_spaces(key, modality, model, digest, dimensions, recipe, config, created_at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (key, modality, model, digest, int(key.rsplit(":", 1)[1]), recipe, dumps(settings), now()))


def _unchanged(backend: EmbeddingBackend, model: str, digest: str) -> None:
    # Asked after the vectors were made: if the weights behind the name are not the expected ones now,
    # whatever made these vectors is not trusted. Replacing a model before the call is caught the same way.
    current = getattr(backend, "current_digest", backend.embedding_digest)
    if current(model) != digest:
        raise OllamaError("embedding_model_changed", "The embedding model changed during indexing or search.")


def checked_vectors(backend: EmbeddingBackend, model: str, digest: str, inputs: list[str],
                    *, keep_alive: str) -> np.ndarray:
    values = backend.embed(model, inputs, keep_alive=keep_alive)
    _unchanged(backend, model, digest)
    return unit_rows(values, len(inputs))


def checked_image_vectors(backend: EmbeddingBackend, model: str, digest: str, images: list[str],
                          *, keep_alive: str) -> np.ndarray:
    values = backend.embed_images(model, images, keep_alive=keep_alive)
    _unchanged(backend, model, digest)
    return unit_rows(values, len(images))
