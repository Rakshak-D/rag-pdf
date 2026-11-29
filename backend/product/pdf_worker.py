"""Sandboxed PDF extraction worker.

Run only through :mod:`backend.product.sandbox`, which starts this file with
``python -I`` in a memory-limited, single-process job, sends one JSON request
on stdin, and reads one JSON result from stdout. The server process never
parses untrusted PDF bytes itself.

Rectangles are reported in PDF user space (origin bottom-left, y up, unrotated)
so the browser's PDF.js viewport can place highlights on rotated pages too.
"""

from __future__ import annotations

import json
import os
import sys


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import layout  # noqa: E402  (loaded from this directory under -I)


MAX_PAGE_TEXT_CHARS = 200_000
MAX_BLOCK_CHARS = 60_000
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


def _page_blocks(page, pymupdf) -> list[layout.Block]:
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
        for line in lines:
            kept = []
            for span in line.get("spans", []):
                key = (round(span["bbox"][0]), round(span["bbox"][1]), span.get("text", ""))
                if key[2].strip() and key in seen_spans:
                    continue
                seen_spans.add(key)
                kept.append(span)
            text = "".join(span.get("text", "") for span in kept)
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
        blocks.append(layout.Block(x0, y0, x1, y1, text[:MAX_BLOCK_CHARS], ndx, ndy, len(blocks)))
    return blocks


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
        unreadable_pages = 0
        for number in range(page_count):
            try:
                page = document.load_page(number)
                inverse = ~page.transformation_matrix
                # Block coordinates are in unrotated page space, so measure that space.
                ordered = layout.reading_order(_page_blocks(page, pymupdf), page.cropbox.width, page.cropbox.height)
                out_blocks: list[dict] = []
                total = 0
                for block in ordered:
                    if total >= MAX_PAGE_TEXT_CHARS:
                        warnings.append("page_text_truncated")
                        break
                    rect = pymupdf.Rect(block.x0, block.y0, block.x1, block.y1) * inverse
                    text = block.text[: MAX_PAGE_TEXT_CHARS - total]
                    total += len(text)
                    out_blocks.append({"text": text, "rect": [round(v, 2) for v in (rect.x0, rect.y0, rect.x1, rect.y1)]})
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
        return {
            "ok": True,
            "page_count": page_count,
            "title": _title(document.metadata or {}, fallback_name),
            "pages": pages,
            "warnings": sorted(set(warnings)),
        }
    finally:
        document.close()


def main() -> int:
    raw = sys.stdin.buffer.read(64 * 1024)
    try:
        request = json.loads(raw)
        for entry in request.get("site_packages", []):
            if isinstance(entry, str) and os.path.isdir(entry) and entry not in sys.path:
                sys.path.append(entry)
        result = extract(request)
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
