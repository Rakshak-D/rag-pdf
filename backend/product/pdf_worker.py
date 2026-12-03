"""Sandboxed PDF extraction worker.

Run only through :mod:`backend.product.sandbox`, which starts this file with
``python -I`` in a memory-limited, single-process job, sends one JSON request
on stdin, and reads one JSON result from stdout. The server process never
parses untrusted PDF bytes itself.

Rectangles are reported in PDF user space (origin bottom-left, y up, unrotated)
so the browser's PDF.js viewport can place highlights on rotated pages too.
"""

from __future__ import annotations

import base64
from collections import Counter
import json
import os
import re
import sys


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import layout  # noqa: E402  (loaded from this directory under -I)
import visual_worker  # noqa: E402


MAX_PAGE_TEXT_CHARS = 200_000
MAX_BLOCK_CHARS = 60_000
MAX_OUTLINE_ENTRIES = 400
COVER_WIDTH = 360
MAX_COVER_BYTES = 400_000
_UNTITLED = {"untitled", "untitled document", "document", "microsoft word", "title", "slide 1", "pdf"}


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("­", "")
    return " ".join(text.split())


def _title(metadata: dict, fallback: str) -> str | None:
    raw = metadata.get("title") if isinstance(metadata, dict) else None
    if not isinstance(raw, str):
        return None
    title = _clean(raw)
    lowered = title.casefold()
    if not 3 <= len(title) <= 200 or lowered in _UNTITLED or lowered.startswith("microsoft word -"):
        return None
    if lowered.endswith((".doc", ".docx", ".pdf", ".tex", ".dvi", ".indd")) or lowered == fallback.casefold():
        return None
    return title


def _page_blocks(page, pymupdf, styles: dict[int, tuple[float, bool]] | None = None) -> list[layout.Block]:
    flags = (
        pymupdf.TEXT_PRESERVE_LIGATURES
        | pymupdf.TEXT_PRESERVE_WHITESPACE
        | pymupdf.TEXT_MEDIABOX_CLIP
        | pymupdf.TEXT_DEHYPHENATE
    )
    data = page.get_text("dict", flags=flags)
    blocks: list[layout.Block] = []
    # Overprinted text (the same span drawn twice at the same spot, a common
    # faux-bold technique in exported PDFs) would otherwise be read twice.
    seen_spans: set[tuple[int, int, str]] = set()
    for raw in data.get("blocks", []):
        if raw.get("type") != 0:
            continue
        lines = raw.get("lines") or []
        parts: list[str] = []
        dx = dy = 0.0
        size = 0.0
        bold_chars = chars = 0
        for line in lines:
            kept = []
            for span in line.get("spans", []):
                key = (round(span["bbox"][0]), round(span["bbox"][1]), span.get("text", ""))
                if key[2].strip() and key in seen_spans:
                    continue
                seen_spans.add(key)
                kept.append(span)
            text = "".join(span.get("text", "") for span in kept)
            for span in kept:
                count = len(span.get("text", "").strip())
                chars += count
                if int(span.get("flags", 0)) & 16:
                    bold_chars += count
                size = max(size, float(span.get("size", 0.0)))
            if text.strip():
                parts.append(text)
                direction = line.get("dir") or (1.0, 0.0)
                dx += direction[0] * len(text)
                dy += direction[1] * len(text)
        text = _clean(" ".join(parts))
        if not text:
            continue
        x0, y0, x1, y1 = raw["bbox"]
        ndx, ndy = layout.normalize_direction(dx, dy)
        if styles is not None:
            styles[len(blocks)] = (round(size * 2) / 2, chars > 0 and bold_chars >= 0.8 * chars)
        blocks.append(layout.Block(x0, y0, x1, y1, text[:MAX_BLOCK_CHARS], ndx, ndy, len(blocks)))
    return blocks


def _bookmarks(document, page_count: int) -> list[dict]:
    """The PDF's own outline (bookmarks), if it has one."""
    try:
        toc = document.get_toc(simple=True)
    except Exception:
        return []
    entries = []
    for item in toc[:MAX_OUTLINE_ENTRIES]:
        if len(item) < 3:
            continue
        level, title, page = item[0], _clean(str(item[1]))[:200], int(item[2])
        if title and 1 <= page <= page_count:
            entries.append({"title": title, "page": page, "level": max(0, min(int(level) - 1, 3))})
    return entries


_HAS_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def _headings(candidates: list[dict]) -> list[dict]:
    """Infer an outline from type size when the PDF has no bookmarks.

    Body text is the size carrying the most characters. A heading is a short
    block set clearly larger than body text (or bold and somewhat larger) that
    is not a running header repeated across pages.
    """
    weight: Counter = Counter()
    for item in candidates:
        weight[item["size"]] += item["chars"]
    if not weight:
        return []
    body = weight.most_common(1)[0][0]
    repeated = Counter(item["text"].casefold() for item in candidates)
    picked = []
    for item in candidates:
        words = item["text"].split()
        larger = item["size"] >= body + 1.5 and item["size"] >= body * 1.15
        emphasised = item["bold"] and item["size"] >= body * 1.08
        if not (larger or emphasised) or not 1 <= len(words) <= 14 or len(item["text"]) > 110:
            continue
        if not _HAS_LETTER.search(item["text"]) or len(item["text"]) < 3 or repeated[item["text"].casefold()] > 2:
            continue
        picked.append(item)
    if len(picked) < 2:
        return []
    sizes = sorted({item["size"] for item in picked}, reverse=True)
    return [{"title": item["text"], "page": item["page"], "level": min(sizes.index(item["size"]), 2), "rect": item["rect"]}
            for item in picked[:MAX_OUTLINE_ENTRIES]]


def _cover(document, pymupdf) -> str | None:
    """A small JPEG of the first page, shown in the library."""
    try:
        page = document.load_page(0)
        zoom = max(0.05, min(COVER_WIDTH / max(1.0, page.rect.width), 3.0))
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, annots=False)
        if pixmap.width * pixmap.height > 4_000_000:
            return None
        data = pixmap.tobytes("jpg", jpg_quality=72)
    except Exception:
        return None
    if not data.startswith(b"\xff\xd8\xff") or len(data) > MAX_COVER_BYTES:
        return None
    return base64.b64encode(data).decode("ascii")


def extract(request: dict) -> dict:
    import pymupdf

    path = request["path"]
    max_pages = int(request["max_pages"])
    fallback_name = request.get("filename", "")
    try:
        document = pymupdf.open(path, filetype="pdf")
    except Exception:
        return {"ok": False, "error": "unreadable_pdf"}
    try:
        if document.needs_pass and not document.authenticate(""):
            return {"ok": False, "error": "password_protected"}
        if document.is_encrypted and document.needs_pass:
            return {"ok": False, "error": "password_protected"}
        page_count = document.page_count
        if page_count <= 0:
            return {"ok": False, "error": "empty_pdf"}
        if page_count > max_pages:
            return {"ok": False, "error": "too_many_pages", "page_count": page_count}
        warnings: list[str] = []
        if document.is_repaired:
            warnings.append("repaired")
        pages: list[dict] = []
        headings: list[dict] = []
        unreadable_pages = 0
        for number in range(page_count):
            try:
                page = document.load_page(number)
                inverse = ~page.transformation_matrix
                styles: dict[int, tuple[float, bool]] = {}
                # Block coordinates are in unrotated page space, so measure that space.
                ordered = layout.reading_order(_page_blocks(page, pymupdf, styles), page.cropbox.width, page.cropbox.height)
                out_blocks: list[dict] = []
                total = 0
                for block in ordered:
                    if total >= MAX_PAGE_TEXT_CHARS:
                        warnings.append("page_text_truncated")
                        break
                    rect = pymupdf.Rect(block.x0, block.y0, block.x1, block.y1) * inverse
                    text = block.text[: MAX_PAGE_TEXT_CHARS - total]
                    total += len(text)
                    box = [round(v, 2) for v in (rect.x0, rect.y0, rect.x1, rect.y1)]
                    out_blocks.append({"text": text, "rect": box})
                    size, bold = styles.get(block.index, (0.0, False))
                    if size and len(headings) < 200_000:
                        headings.append({"text": text[:200], "page": number + 1, "size": size, "bold": bold,
                                         "chars": len(text), "rect": box})
                area = max(1.0, abs(page.rect.width * page.rect.height))
                image_area = 0.0
                try:
                    for info in page.get_image_info():
                        box = pymupdf.Rect(info["bbox"]) & page.rect
                        if not box.is_empty:
                            image_area += abs(box.width * box.height)
                except Exception:
                    pass
                pages.append({
                    "page": number + 1,
                    "width": round(page.cropbox.width, 2),
                    "height": round(page.cropbox.height, 2),
                    "rotation": int(page.rotation),
                    "blocks": out_blocks,
                    "chars": total,
                    "image_coverage": round(min(1.0, image_area / area), 3),
                })
            except Exception:
                unreadable_pages += 1
                pages.append({"page": number + 1, "width": 0, "height": 0, "rotation": 0, "blocks": [], "chars": 0,
                              "image_coverage": 0.0, "unreadable": True})
        if unreadable_pages:
            warnings.append("unreadable_pages")
        outline = _bookmarks(document, page_count)
        source = "bookmarks" if outline else None
        if not outline:
            outline = _headings(headings)
            source = "headings" if outline else None
        result = {
            "ok": True,
            "page_count": page_count,
            "title": _title(document.metadata or {}, fallback_name),
            "pages": pages,
            "warnings": sorted(set(warnings)),
            "outline": outline,
            "outline_source": source,
            "cover": _cover(document, pymupdf),
        }
        if request.get("mode") == "details":
            del result["pages"]  # only the outline and cover were asked for
        return result
    finally:
        document.close()


def main() -> int:
    raw = sys.stdin.buffer.read(64 * 1024)
    try:
        request = json.loads(raw)
        for entry in request.get("site_packages", []):
            if isinstance(entry, str) and os.path.isdir(entry) and entry not in sys.path:
                sys.path.append(entry)
        # "regions" and "region" answer a question about one page; everything else reads the document.
        result = visual_worker.handle(request) if request.get("mode") in {"regions", "region", "metadata", "figures", "crops"} else extract(request)
    except MemoryError:
        result = {"ok": False, "error": "pdf_too_complex"}
    except Exception:
        result = {"ok": False, "error": "extraction_failed"}
    payload = json.dumps(result, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
