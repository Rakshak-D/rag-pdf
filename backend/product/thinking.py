"""What a model accepts for ``think``, and how a person's choice maps onto it.

Ollama's ``/api/show`` lists the accepted values per model (for example ``[false, true]``, or level
names). Only those are offered: with Ollama 0.40.16 a level sent to an on/off model is accepted
silently and changes nothing, so offering levels there would be a control that does nothing.
"""

from __future__ import annotations


LEVELS = ("low", "medium", "high", "max")
CHOICES = ("off", "on", *LEVELS)
#: Extra tokens allowed when thinking: reasoning counts against the same limit as the answer
#: (measured with gemma4:e2b and lfm3-vl: 500 to 3,500 characters of reasoning for short questions).
BUDGET = 3072
#: Reasoning kept with a saved answer.
MAX_KEPT_CHARS = 60_000


def options(values: list) -> list[str]:
    """The choices to offer for a model: empty when it cannot think."""
    if not values:
        return []
    offered = ["off"] if False in values else []
    levels = [level for level in LEVELS if level in values]
    return offered + (levels or (["on"] if True in values else []))


def resolve(choice: str | None, values: list) -> bool | str | None:
    """The ``think`` value to send: None for models that cannot think."""
    if not values:
        return None
    levels = [level for level in LEVELS if level in values]
    if choice in (None, "off"):
        # A model that cannot be switched off thinks as little as it can.
        return False if False in values else (levels[0] if levels else True)
    if choice in levels:
        return choice
    if True in values:
        return True
    return "medium" if "medium" in levels else (levels[0] if levels else False)


def is_on(think: bool | str | None) -> bool:
    return think is True or isinstance(think, str)
