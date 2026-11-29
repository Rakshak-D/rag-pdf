"""Split extracted pages into retrieval passages that remember where they came from.

Passages never cross a page, so every citation names one page. Each passage
keeps the PDF-space rectangles of the blocks it covers, which the viewer uses
to highlight the evidence. Sizes are measured in words, which avoids tokenizer
downloads and special-token failures; the limits sit well inside the context
of common local embedding models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Iterable


TARGET_WORDS = 170
MAX_WORDS = 240
OVERLAP_WORDS = 30
_SENTENCE_END = re.compile(r"(?<=[.!?。！？])\s+")


@dataclass
class Passage:
    page: int
    text: str
    rects: list[list[float]] = field(default_factory=list)

    @property
    def words(self) -> int:
        return len(self.text.split())


@dataclass
class _Unit:
    text: str
    rect: list[float]
    words: int


def _pieces(text: str, limit: int) -> list[str]:
    """Split one oversized block at sentence, then word, boundaries."""
    words = text.split()
    if len(words) <= limit:
        return [text]
    pieces: list[str] = []
    current: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        sentence_words = sentence.split()
        while len(sentence_words) > limit:
            if current:
                pieces.append(" ".join(current))
                current = []
            pieces.append(" ".join(sentence_words[:limit]))
            sentence_words = sentence_words[limit:]
        if len(current) + len(sentence_words) > limit and current:
            pieces.append(" ".join(current))
            current = []
        current.extend(sentence_words)
    if current:
        pieces.append(" ".join(current))
    return pieces


def _units(blocks: Iterable[dict[str, Any]]) -> list[_Unit]:
    units: list[_Unit] = []
    for block in blocks:
        text = " ".join(str(block.get("text", "")).split())
        if not text:
            continue
        rect = [float(value) for value in block.get("rect", [0, 0, 0, 0])][:4]
        for piece in _pieces(text, MAX_WORDS):
            units.append(_Unit(piece, rect, len(piece.split())))
    return units


def _stacked(a: list[float], b: list[float]) -> bool:
    """True when two boxes are consecutive lines of one text column (either axis)."""
    ax0, ay0, ax1, ay1 = min(a[0], a[2]), min(a[1], a[3]), max(a[0], a[2]), max(a[1], a[3])
    bx0, by0, bx1, by1 = min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])
    # A line box stacks along its thin axis: horizontal text stacks vertically,
    # rotated (vertical) text stacks horizontally. Side-by-side columns never merge.
    horizontal_text = (by1 - by0) <= (bx1 - bx0)
    axes = [((ax0, ax1, bx0, bx1), (ay0, ay1, by0, by1))] if horizontal_text else [((ay0, ay1, by0, by1), (ax0, ax1, bx0, bx1))]
    for (s0, s1, t0, t1), (u0, u1, v0, v1) in axes:
        overlap = min(s1, t1) - max(s0, t0)
        narrower = max(1.0, min(s1 - s0, t1 - t0))
        gap = max(u0, v0) - min(u1, v1)
        thinner = max(1.0, min(u1 - u0, v1 - v0))
        if overlap >= 0.6 * narrower and gap <= 1.2 * thinner:
            return True
    return False


def merge_rects(rects: list[list[float]]) -> list[list[float]]:
    """Merge consecutive line boxes into paragraph regions for clean highlighting."""
    merged: list[list[float]] = []
    for rect in rects:
        if merged and _stacked(merged[-1], rect):
            last = merged[-1]
            merged[-1] = [min(last[0], rect[0]), min(last[1], rect[1]), max(last[2], rect[2]), max(last[3], rect[3])]
        elif rect not in merged:
            merged.append(list(rect))
    return merged


def _passage(page: int, units: list[_Unit]) -> Passage:
    rects: list[list[float]] = []
    for unit in units:
        if unit.rect not in rects:
            rects.append(unit.rect)
    return Passage(page, " ".join(unit.text for unit in units), merge_rects(rects))


def _overlap(units: list[_Unit]) -> list[_Unit]:
    carried: list[_Unit] = []
    total = 0
    for unit in reversed(units):
        if total + unit.words > OVERLAP_WORDS:
            if not carried:
                tail = unit.text.split()[-OVERLAP_WORDS:]
                carried.append(_Unit(" ".join(tail), unit.rect, len(tail)))
            break
        carried.insert(0, unit)
        total += unit.words
    return carried


def chunk_page(page: int, blocks: Iterable[dict[str, Any]]) -> list[Passage]:
    """Group a page's blocks into passages of about ``TARGET_WORDS`` words.

    A passage may exceed ``MAX_WORDS`` only by its carried overlap.
    """

    def words(items: list[_Unit]) -> int:
        return sum(unit.words for unit in items)

    passages: list[Passage] = []
    carried: list[_Unit] = []
    fresh: list[_Unit] = []
    for unit in _units(blocks):
        if fresh and words(carried) + words(fresh) + unit.words > MAX_WORDS:
            passages.append(_passage(page, carried + fresh))
            carried, fresh = _overlap(carried + fresh), []
        fresh.append(unit)
        if words(carried) + words(fresh) >= TARGET_WORDS:
            passages.append(_passage(page, carried + fresh))
            carried, fresh = _overlap(carried + fresh), []
    if fresh:
        if passages and words(fresh) < 25 and passages[-1].words + words(fresh) <= MAX_WORDS + 40:
            # Fold a short remainder into the previous passage rather than
            # emitting a fragment that mostly repeats the overlap.
            last = passages[-1]
            last.text = " ".join([last.text] + [unit.text for unit in fresh])
            last.rects = merge_rects(last.rects + [unit.rect for unit in fresh])
        else:
            passages.append(_passage(page, carried + fresh))
    return passages


def chunk_document(pages: Iterable[dict[str, Any]]) -> list[Passage]:
    passages: list[Passage] = []
    for page in pages:
        passages.extend(chunk_page(int(page["page"]), page.get("blocks", [])))
    return passages


def page_text(blocks: Iterable[dict[str, Any]]) -> str:
    """Reading-order text of one page for the accessible page view."""
    return "\n\n".join(" ".join(str(block.get("text", "")).split()) for block in blocks if str(block.get("text", "")).strip())
