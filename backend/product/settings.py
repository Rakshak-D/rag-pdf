"""User settings stored in the database, and model selection."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import math
import re
from typing import Any, Callable

from .db import Database, dumps, loads
from .ollama import ModelInfo, valid_model_name
from .providers import embeds_images, is_multimodal, is_research
from .thinking import CHOICES as THINKING_CHOICES


RECOMMENDED_EMBEDDING_MODEL = "nomic-embed-text"
RECOMMENDED_CHAT_MODEL = "gemma3:4b"
RECOMMENDED_VISUAL_MODEL = "embeddinggemma-2:740m"
#: How search works. "unified": one multimodal model embeds passages and pictures into one space.
#: "specialized": separate passage and picture models. "text": passages only; pictures are found by
#: their captions. None: not chosen, so passages keep their model and pictures use an installed,
#: measured multimodal model when there is one.
RETRIEVAL_MODES = ("unified", "specialized", "text")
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
    #: The model that looks at figures; ``None`` picks one that can read images.
    vision_model: str | None = None
    #: Whether answers think first, for models that can: "off", "on" or a level the model offers.
    thinking: str = "off"
    #: Whether saved memories are given to answers that are not from documents.
    memory_enabled: bool = False
    retrieval_mode: str | None = None
    #: The picture model in specialized mode.
    visual_model: str | None = None
    keyword_only: bool = False

    def validate(self) -> "Settings":
        for name in ("chat_model", "embedding_model", "vision_model", "visual_model"):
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
        if self.retrieval_mode is not None and self.retrieval_mode not in RETRIEVAL_MODES:
            raise SettingsError("retrieval_mode")
        if self.thinking not in THINKING_CHOICES:
            raise SettingsError("thinking")
        if not isinstance(self.keyword_only, bool):
            raise SettingsError("keyword_only")
        if not isinstance(self.memory_enabled, bool):
            raise SettingsError("memory_enabled")
        if not isinstance(self.keep_alive, str) or not _KEEP_ALIVE.fullmatch(self.keep_alive):
            raise SettingsError("keep_alive")
        return self


_FIELDS = {item.name for item in fields(Settings)}


class SettingsStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self) -> Settings:
        with self._db.connect() as conn:
            return self.get_in(conn)

    @staticmethod
    def get_in(conn) -> Settings:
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
        with self._db.transaction() as conn:
            return self.update_in(conn, changes)

    def update_in(self, conn, changes: dict[str, Any]) -> Settings:
        unknown = set(changes) - _FIELDS
        if unknown:
            raise SettingsError(sorted(unknown)[0])
        current = asdict(self.get_in(conn))
        current.update(changes)
        updated = Settings(**current).validate()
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
    # Research models are only ever chosen by hand.
    embedders = [model for model in embedders if not is_research(model.name) and not model.name.startswith(("cloud:", "onnx:"))]
    for model in embedders:
        if model.name.split(":")[0] == RECOMMENDED_EMBEDDING_MODEL:
            return model.name
    return embedders[0].name if embedders else None


@dataclass(frozen=True)
class VisualChoice:
    """What the settings ask picture search to use."""

    mode: str                       # the effective configuration: "unified", "specialized" or "text"
    model: str | None = None        # the picture model; None: no picture search
    problem: str | None = None      # why the chosen configuration cannot be built


def pick_visual_model(models: list[ModelInfo], settings: Settings, text_model: str | None,
                      calibrated: Callable[[str], bool] = lambda _name: True) -> VisualChoice:
    """The picture model for the chosen configuration. A chosen model is never silently replaced.

    ``calibrated`` limits the automatic choice to models whose display thresholds were measured.
    """
    by_name = {model.name: model for model in models}
    text = by_name.get(text_model or "")
    mode = settings.retrieval_mode
    if mode == "text":
        return VisualChoice("text")
    if mode == "unified":
        if text is None:
            return VisualChoice("unified", problem="text_model_missing")
        return VisualChoice("unified", text.name) if is_multimodal(text) else VisualChoice("unified", problem="model_not_multimodal")
    if mode == "specialized":
        chosen = by_name.get(settings.visual_model or "")
        if chosen is None:
            return VisualChoice("specialized", problem="visual_model_missing" if settings.visual_model else "visual_model_unset")
        return VisualChoice("specialized", chosen.name) if embeds_images(chosen) else VisualChoice("specialized", problem="model_cannot_see")
    if text is not None and is_multimodal(text) and calibrated(text.name):
        return VisualChoice("unified", text.name)
    for model in models:
        if not is_research(model.name) and embeds_images(model) and calibrated(model.name):
            return VisualChoice("specialized", model.name)
    return VisualChoice("text")
