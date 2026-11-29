"""User settings stored in the database, and model selection."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import math
import re
from typing import Any

from .db import Database, dumps, loads
from .ollama import ModelInfo, valid_model_name


RECOMMENDED_EMBEDDING_MODEL = "nomic-embed-text"
RECOMMENDED_CHAT_MODEL = "gemma3:4b"
_KEEP_ALIVE = re.compile(r"^(?:0|-1|[1-9][0-9]{0,3}[smh])$")


class SettingsError(ValueError):
    def __init__(self, field: str) -> None:
        self.field = field
        super().__init__(f"invalid setting: {field}")


@dataclass(frozen=True)
class Settings:
    chat_model: str | None = None
    embedding_model: str | None = None
    temperature: float = 0.3
    context_window: int = 8192
    max_answer_tokens: int = 1024
    sources_per_answer: int = 8
    keep_alive: str = "5m"

    def validate(self) -> "Settings":
        for name in ("chat_model", "embedding_model"):
            value = getattr(self, name)
            if value is not None and not valid_model_name(value):
                raise SettingsError(name)
        if isinstance(self.temperature, bool) or not isinstance(self.temperature, (int, float)) \
                or not math.isfinite(self.temperature) or not 0 <= self.temperature <= 1.5:
            raise SettingsError("temperature")
        for name, low, high in (("context_window", 2048, 131072), ("max_answer_tokens", 64, 8192), ("sources_per_answer", 2, 16)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise SettingsError(name)
        if not isinstance(self.keep_alive, str) or not _KEEP_ALIVE.fullmatch(self.keep_alive):
            raise SettingsError("keep_alive")
        return self


_FIELDS = {item.name for item in fields(Settings)}


class SettingsStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self) -> Settings:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'user.%'").fetchall()
        values: dict[str, Any] = {}
        for row in rows:
            name = row["key"].removeprefix("user.")
            if name in _FIELDS:
                values[name] = loads(row["value"], None)
        try:
            return Settings(**values).validate()
        except (SettingsError, TypeError):
            # A damaged value falls back to defaults rather than blocking startup.
            clean = {}
            for name, value in values.items():
                try:
                    Settings(**{name: value}).validate()
                    clean[name] = value
                except (SettingsError, TypeError):
                    continue
            return Settings(**clean)

    def update(self, changes: dict[str, Any]) -> Settings:
        unknown = set(changes) - _FIELDS
        if unknown:
            raise SettingsError(sorted(unknown)[0])
        current = asdict(self.get())
        current.update(changes)
        updated = Settings(**current).validate()
        with self._db.transaction() as conn:
            for name in changes:
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (f"user.{name}", dumps(getattr(updated, name))),
                )
        return updated


def pick_chat_model(models: list[ModelInfo], preferred: str | None) -> str | None:
    chat = [model for model in models if model.can_chat and not model.can_embed]
    names = {model.name for model in chat}
    if preferred:
        # An explicit choice is never silently replaced; the UI reports it missing.
        return preferred if preferred in names else None
    if not chat:
        return None
    # Prefer the most capable model that still runs comfortably on a laptop.
    comfortable = [model for model in chat if 0 < model.parameters <= 14e9] or chat
    return max(comfortable, key=lambda model: (model.parameters, model.size_bytes)).name


def pick_embedding_model(models: list[ModelInfo], preferred: str | None) -> str | None:
    embedders = [model for model in models if model.can_embed]
    names = {model.name for model in embedders}
    if preferred:
        return preferred if preferred in names else None
    for model in embedders:
        if model.name.split(":")[0] == RECOMMENDED_EMBEDDING_MODEL:
            return model.name
    return embedders[0].name if embedders else None
