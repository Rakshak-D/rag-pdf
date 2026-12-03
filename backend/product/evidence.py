"""Collected evidence: several passages and pictures asked about together, in the order they were chosen.

Nothing is ever dropped silently: a collection over a limit, or too large for the model's context,
is refused with the reason before anything is stored.
"""

from __future__ import annotations

import re
from typing import Any

MAX_ITEMS = 12
#: lfm3-vl:latest kept 8 images apart when probed; 6 leaves room and keeps a question quick.
MAX_IMAGES = 6
MAX_TEXT_CHARS = 12_000
#: Long side of each image in a collection (about 230 prompt tokens each with lfm3-vl).
IMAGE_SIDE = 768
IMAGE_TOKENS = 300
INNER_TEXT_CHARS = 700
PICTURE_ORDER = ("first", "second", "third", "fourth", "fifth", "sixth")

SET_SYSTEM = (
    "You are RAG-PDF. The user collected excerpts from their documents. They are numbered in the order chosen; "
    "some are passages and some are pictures attached as images, in the same order as the picture excerpts. "
    "Answer only from these excerpts and cite each statement with its excerpt number, such as [2]. "
    "Use the bracketed source number at the start of each Picture or Passage entry. "
    "Keep the pictures apart: say something about a picture only if its own image shows it. "
    "If a label, number or detail is not shown or cannot be read, say so; never guess it. "
    "Be concise and answer in your own words."
)

MIXED_SET_SYSTEM = (
    "Answer only from the supplied passages and attached pictures. "
    "A passage has an ID starting with T and a picture has an ID starting with I. "
    "The first image is [I1], the second image is [I2], and so on. "
    "After each claim copy the exact bracketed ID of the excerpt that supports it. "
    "Cite consecutive IDs separately, for example [T1][I2]. Never use bare numbers as citations. "
    "Use only a picture's own image for claims about it. If a fact is missing or unclear, say so."
)
_MIXED_MARKER = re.compile(
    r"[\[【]\s*((?:[A-Z]?\d+)(?:\s*(?:,|;|–|-|and)\s*[A-Z]?\d+)*)\s*[\]】]", re.IGNORECASE
)
_NUMBER = re.compile(r"\b\d+(?:[.,]\d+)*")


def citation_ids(kinds: list[bool]) -> list[str]:
    """Assign independent picture and passage ordinals in collection order."""
    counts = {True: 0, False: 0}
    ids = []
    for picture in kinds:
        counts[picture] += 1
        ids.append(f"{'I' if picture else 'T'}{counts[picture]}")
    return ids


def wants_separate_summary(question: str) -> bool:
    """A broad request to explain the selection as a whole."""
    return bool(re.fullmatch(
        r"(?:please\s+)?(?:explain|describe|summari[sz]e|give (?:me )?an? overview of)\s+"
        r"(?:about\s+|what\s+)?(?:(?:the|this|these)\s+)?(?:(?:given|selected|collected|attached)\s+)?"
        r"(?:data|evidence|materials?|selections?|items?|sources?|this|these)(?:\s+(?:show|mean))?[.?!]*",
        question.strip(), re.IGNORECASE,
    ))


def resolve_mixed_citations(text: str, ids: list[str],
                            sources: list[dict[str, Any]]) -> tuple[str, list[int]]:
    """Map exact typed markers to stored source numbers. Discard ambiguous markers."""
    positions = {source_id: position for position, source_id in enumerate(ids, start=1)}
    cited: list[int] = []

    def numbers(fragment: str) -> set[str]:
        return {number.replace(",", "") for number in _NUMBER.findall(fragment)}

    def resolve_sentence(sentence: str) -> str:
        claims = numbers(_MIXED_MARKER.sub("", sentence))

        def replace(match: re.Match[str]) -> str:
            marker = match.group(1)
            number = positions.get(marker)
            if number is None:
                return ""
            # A passage with none of the reported numbers cannot corroborate a
            # mixed answer's literal reading. Keep other links subject to review.
            if claims and marker.startswith("T") and not claims & numbers(sources[number - 1]["text"]):
                return ""
            if number not in cited:
                cited.append(number)
            return f"[{number}]"

        return _MIXED_MARKER.sub(replace, sentence)

    resolved = "".join(resolve_sentence(sentence) for sentence in re.split(r"(?<=[.!?])(?=\s)|(?<=\n)", text))
    resolved = re.sub(r"[ \t]+([.,;:!?])", r"\1", resolved)
    return re.sub(r"[ \t]{2,}", " ", resolved).strip(), cited


def estimate_tokens(items: list[dict[str, Any]], views: list[dict[str, Any] | None], history_chars: int) -> int:
    """A cautious estimate of the prompt: about 3.2 characters per token, and a fixed cost per image."""
    characters = history_chars
    images = 0
    for item, view in zip(items, views):
        if view is None:
            characters += len(item["text"]) + 90
        else:
            images += 1
            characters += len(view["caption"]) + min(len(view["text"]), INNER_TEXT_CHARS) + 120
    return int(characters / 3.2) + images * IMAGE_TOKENS + 350


def build(question: str, items: list[dict[str, Any]], views: list[dict[str, Any] | None],
          titles: dict[str, str], ids: list[str] | None = None) -> tuple[list[dict[str, Any]], str, list[str]]:
    """(sources, prompt, images) for one collection. Source numbers follow the order of selection."""
    sources: list[dict[str, Any]] = []
    lines: list[str] = []
    images: list[str] = []
    for number, (item, view) in enumerate(zip(items, views), start=1):
        marker = ids[number - 1] if ids is not None else str(number)
        title = titles.get(item["document_id"], "")
        source = {"n": number, "document_id": item["document_id"], "document_title": title, "page": item["page"],
                  "text": item["text"], "rects": item["rects"], "cited": False}
        if view is None:
            lines.append(f"[{marker}] Passage from page {item['page']} of “{title}”:\n“{item['text']}”")
        else:
            images.append(view["image"])
            source.update(kind="figure", text=view["caption"] or "Selected region", rects=[view["rect"]])
            if view.get("shape"):
                source["shape"] = view["shape"]
            part = [f"[{marker}] Picture from page {item['page']} of “{title}”: the {PICTURE_ORDER[len(images) - 1]} attached picture."]
            if view["caption"]:
                part.append(f"Caption: {view['caption']}")
            if view["text"]:
                inner = view["text"][:INNER_TEXT_CHARS]
                shortened = " (shortened)" if len(view["text"]) > INNER_TEXT_CHARS else ""
                part.append(f"Text printed in this picture, from the PDF{shortened}:\n{inner}")
            lines.append("\n".join(part))
        sources.append(source)
    listing = "\n\n".join(lines)
    return sources, f"Excerpts:\n\n{listing}\n\nQuestion: {question}", images
