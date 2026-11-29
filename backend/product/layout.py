"""Reading order for PDF text blocks (pure Python; imported by the PDF worker).

Blocks are ordered with a recursive XY-cut performed in the page's dominant
text direction. At every region a vertical whitespace channel that runs the
full height of the region (a column gutter) is preferred over horizontal cuts.
This keeps each column's sentences together even when paragraph gaps in
neighbouring columns happen to line up, while full-width headings, figures and
captions still split the page into separate bands.

This module must not import anything outside the standard library, because the
sandboxed worker loads it without the package on ``sys.path``.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence


@dataclass(frozen=True)
class Block:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    # Unit reading direction of the block's lines in page space (y grows down).
    dx: float = 1.0
    dy: float = 0.0
    index: int = 0


Rect = tuple[float, float, float, float]


def dominant_direction(blocks: Sequence[Block]) -> tuple[int, int]:
    """Return the page's main reading direction snapped to 90 degrees."""
    weights: dict[tuple[int, int], float] = {}
    for block in blocks:
        if abs(block.dx) >= abs(block.dy):
            key = (1 if block.dx >= 0 else -1, 0)
        else:
            key = (0, 1 if block.dy >= 0 else -1)
        weights[key] = weights.get(key, 0.0) + max(1, len(block.text))
    if not weights:
        return (1, 0)
    return max(weights.items(), key=lambda item: item[1])[0]


def _to_reading_frame(rect: Rect, direction: tuple[int, int]) -> Rect:
    """Rotate a page rectangle so text in ``direction`` reads left-to-right."""
    x0, y0, x1, y1 = rect
    if direction == (1, 0):
        return rect
    if direction == (-1, 0):  # upside down
        return (-x1, -y1, -x0, -y0)
    if direction == (0, -1):  # reads bottom-to-top (rotated 90 degrees counter-clockwise)
        return (-y1, x0, -y0, x1)
    # (0, 1): reads top-to-bottom (rotated 90 degrees clockwise)
    return (y0, -x1, y1, -x0)


def _vertical_cut(rects: list[tuple[Rect, int]], min_gap: float) -> float | None:
    """Return the x of the widest full-height gutter, if any."""
    spans = sorted((rect[0], rect[2]) for rect, _ in rects)
    best: tuple[float, float] | None = None
    reach = spans[0][1]
    for start, end in spans[1:]:
        gap = start - reach
        if gap >= min_gap and (best is None or gap > best[0]):
            best = (gap, (reach + start) / 2)
        reach = max(reach, end)
    return None if best is None else best[1]


def _horizontal_cuts(rects: list[tuple[Rect, int]], min_gap: float) -> list[float]:
    spans = sorted((rect[1], rect[3]) for rect, _ in rects)
    cuts: list[float] = []
    reach = spans[0][1]
    for start, end in spans[1:]:
        if start - reach >= min_gap:
            cuts.append((reach + start) / 2)
        reach = max(reach, end)
    return cuts


def _significant_columns(left: list[tuple[Rect, int]], right: list[tuple[Rect, int]]) -> bool:
    """A gutter only counts when both sides hold real, vertically overlapping text."""
    if not left or not right:
        return False
    left_top = min(r[1] for r, _ in left)
    left_bottom = max(r[3] for r, _ in left)
    right_top = min(r[1] for r, _ in right)
    right_bottom = max(r[3] for r, _ in right)
    overlap = min(left_bottom, right_bottom) - max(left_top, right_top)
    shorter = min(left_bottom - left_top, right_bottom - right_top)
    return overlap > 0 and overlap >= 0.25 * max(shorter, 1.0)


def _gutter_of(items: list[tuple[Rect, int]], min_column_gap: float) -> float | None:
    """The x of a significant, uncrossed column gutter in ``items``, if any."""
    if len(items) < 2:
        return None
    cut = _vertical_cut(items, min_column_gap)
    if cut is None:
        return None
    left = [item for item in items if (item[0][0] + item[0][2]) / 2 < cut]
    right = [item for item in items if (item[0][0] + item[0][2]) / 2 >= cut]
    return cut if _significant_columns(left, right) else None


def _merge_column_bands(
    bands: list[list[tuple[Rect, int]]], min_column_gap: float
) -> list[tuple[list[tuple[Rect, int]], float | None]]:
    """Rejoin horizontal bands that belong to the same run of columns.

    Paragraph gaps in neighbouring columns sometimes line up, and a column can
    start higher than its neighbour (beside a figure). Either produces a
    horizontal cut through a multi-column region. From each band, the longest
    run of following bands whose union still has an uncrossed gutter is joined.
    """
    merged: list[tuple[list[tuple[Rect, int]], float | None]] = []
    start = 0
    while start < len(bands):
        best_end, best_gutter = start, _gutter_of(bands[start], min_column_gap)
        union = list(bands[start])
        for end in range(start + 1, len(bands)):
            union = union + bands[end]
            gutter = _gutter_of(union, min_column_gap)
            if gutter is not None:
                best_end, best_gutter = end, gutter
        merged.append(([item for band in bands[start:best_end + 1] for item in band], best_gutter))
        start = best_end + 1
    return merged


def _split_by_gutter(rects: list[tuple[Rect, int]], gutter: float) -> tuple[list[tuple[Rect, int]], list[tuple[Rect, int]]]:
    left = [item for item in rects if (item[0][0] + item[0][2]) / 2 < gutter]
    right = [item for item in rects if (item[0][0] + item[0][2]) / 2 >= gutter]
    return left, right


def _columns_with_separators(
    rects: list[tuple[Rect, int]], min_column_gap: float, min_row_gap: float, depth: int
) -> list[int] | None:
    """Order columns interrupted by wide blocks (titles, figures, footers).

    The gutter is located using column-width blocks only; blocks that cross it
    become separators between independent column sections.
    """
    region_width = max(r[2] for r, _ in rects) - min(r[0] for r, _ in rects)
    narrow = [item for item in rects if (item[0][2] - item[0][0]) <= 0.55 * region_width]
    if len(narrow) < 2 or len(narrow) == len(rects):
        return None
    gutter = _gutter_of(narrow, min_column_gap)
    if gutter is None:
        return None
    spanning = sorted((item for item in rects if item[0][0] < gutter < item[0][2]), key=lambda item: item[0][1])
    if not spanning or len(spanning) > len(rects) // 2:
        return None
    others = [item for item in rects if not (item[0][0] < gutter < item[0][2])]
    sections: list[list[tuple[Rect, int]]] = [[] for _ in range(len(spanning) + 1)]
    for item in others:
        centre = (item[0][1] + item[0][3]) / 2
        sections[sum(1 for sep in spanning if centre > (sep[0][1] + sep[0][3]) / 2)].append(item)
    ordered: list[int] = []
    for position, section in enumerate(sections):
        if section:
            ordered.extend(_xy_cut(section, min_column_gap, min_row_gap, depth + 1))
        if position < len(spanning):
            ordered.append(spanning[position][1])
    return ordered


def _xy_cut(rects: list[tuple[Rect, int]], min_column_gap: float, min_row_gap: float, depth: int = 0) -> list[int]:
    if len(rects) <= 1 or depth > 64:
        return [index for _, index in sorted(rects, key=lambda item: (item[0][1], item[0][0]))]

    gutter = _gutter_of(rects, min_column_gap)
    if gutter is not None:
        left, right = _split_by_gutter(rects, gutter)
        return _xy_cut(left, min_column_gap, min_row_gap, depth + 1) + _xy_cut(right, min_column_gap, min_row_gap, depth + 1)

    separated = _columns_with_separators(rects, min_column_gap, min_row_gap, depth)
    if separated is not None:
        return separated

    cuts = _horizontal_cuts(rects, min_row_gap)
    if cuts:
        bands: list[list[tuple[Rect, int]]] = [[] for _ in range(len(cuts) + 1)]
        for item in rects:
            centre = (item[0][1] + item[0][3]) / 2
            position = sum(1 for value in cuts if centre > value)
            bands[position].append(item)
        groups = _merge_column_bands([band for band in bands if band], min_column_gap)
        if len(groups) > 1 or groups[0][1] is not None:
            ordered: list[int] = []
            for band, band_gutter in groups:
                if band_gutter is None:
                    ordered.extend(_xy_cut(band, min_column_gap, min_row_gap, depth + 1))
                    continue
                for side in _split_by_gutter(band, band_gutter):
                    ordered.extend(_xy_cut(side, min_column_gap, min_row_gap, depth + 1))
            return ordered

    # No clean cut: overlapping blocks. Fall back to top-to-bottom, left-to-right.
    return [index for _, index in sorted(rects, key=lambda item: (round(item[0][1], 1), item[0][0]))]


def reading_order(blocks: Sequence[Block], page_width: float, page_height: float) -> list[Block]:
    """Return ``blocks`` in natural reading order."""
    if len(blocks) <= 1:
        return list(blocks)
    direction = dominant_direction(blocks)
    frame_width = page_width if direction[1] == 0 else page_height
    rects = [(_to_reading_frame((b.x0, b.y0, b.x1, b.y1), direction), i) for i, b in enumerate(blocks)]
    min_column_gap = max(7.0, 0.012 * frame_width)
    heights = sorted(max(0.5, r[3] - r[1]) for r, _ in rects)
    min_row_gap = max(1.0, min(6.0, heights[len(heights) // 2] * 0.15))
    order = _xy_cut(rects, min_column_gap, min_row_gap)
    return [blocks[i] for i in order]


def normalize_direction(dx: float, dy: float) -> tuple[float, float]:
    length = math.hypot(dx, dy)
    if length == 0 or not math.isfinite(length):
        return (1.0, 0.0)
    return (dx / length, dy / length)
