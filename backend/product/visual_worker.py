"""Visual work for the sandboxed PDF worker: find the pictures on a page, and render one region.

Imported by :mod:`pdf_worker` from its own directory (``python -I``), so it must
only need the standard library and PyMuPDF. All rectangles cross the boundary
in PDF user space (origin bottom-left, y up, unrotated), the space PDF.js
viewports convert to, so a region keeps its meaning at any zoom or rotation.

Two coordinate conversions are used:

* ``pdf * page.transformation_matrix`` gives MuPDF's unrotated page space
  (the space of text blocks, image boxes and drawings);
* ``unrotated * page.rotation_matrix`` gives the displayed page (the space a
  render clip is expressed in).
"""

from __future__ import annotations

import base64
import re


MIN_SIDE = 30.0            # points; smaller detections are rules, bullets and icons
MIN_AREA_SHARE = 0.012     # of the page
MAX_AREA_SHARE = 0.9       # a page-sized picture (a scan) is not a "figure": select part of it by hand
MERGE_GAP = 8.0
MAX_REGIONS = 24
MAX_DRAWINGS = 6000        # a page with more paths than this is detected from its images only
MIN_LONG_SIDE = 192
MAX_LONG_SIDE = 1600
MAX_PIXELS = 2_600_000
THUMB_SIDE = 520
MAX_INSIDE_CHARS = 3000
MAX_CAPTION_CHARS = 400
MAX_NEARBY_CHARS = 1400
MAX_SHAPE_POINTS = 64      # points kept for a clip outline
MAX_SCAN_PAGES = 400       # a whole-document figure scan stops here
MAX_FIGURES = 240
MAX_CROPS = 16             # regions rendered by one "crops" request
SCAN_COVERAGE = 0.9        # a page without text that one picture covers this much is a scan
MAX_PAGE_TEXT_FOR_SCAN = 20
_CAPTION = re.compile(r"^\s*(?:fig(?:ure|\.)?|table|chart|diagram|photo(?:graph)?|image|plate|scheme|graph)\b", re.IGNORECASE)


# Captions that name their picture by where it is: "Right: ...", "Top left: ...".
_PLACED_CAPTION = re.compile(r"^\s*(?:top|bottom|left|right|above|below|upper|lower)(?:\s+(?:left|right|row|panel))?\s*[:(]", re.IGNORECASE)


# One caption under pictures set side by side: "... the solar system (left) and the launch (right)."
_SHARED_CAPTION = re.compile(r"\((?:left|right|top|bottom|center|centre|above|below)\)", re.IGNORECASE)


def _clean(text: str) -> str:
    return " ".join(text.replace("\x00", "").replace("\xad", "").split())


def _to_pdf(page, rect) -> list[float]:
    """An unrotated-page rectangle in PDF user space."""
    box = rect * ~page.transformation_matrix
    box.normalize()
    return [round(float(v), 2) for v in (box.x0, box.y0, box.x1, box.y1)]


def _from_pdf(page, values, pymupdf):
    """PDF user space to unrotated page space."""
    box = pymupdf.Rect(*values) * page.transformation_matrix
    box.normalize()
    return box


def _unrotated_bounds(page, pymupdf):
    """The visible page in unrotated space (the crop box, moved to the origin)."""
    box = pymupdf.Rect(page.rect) * page.derotation_matrix
    box.normalize()
    return box


def _blocks(page, pymupdf) -> list[tuple]:
    """(rect, text, size) for every text block, in unrotated page space."""
    flags = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP | pymupdf.TEXT_DEHYPHENATE
    out = []
    for raw in page.get_text("dict", flags=flags).get("blocks", []):
        if raw.get("type") != 0:
            continue
        parts, size = [], 0.0
        for line in raw.get("lines") or []:
            spans = line.get("spans", [])
            parts.append("".join(s.get("text", "") for s in spans))
            size = max([size] + [float(s.get("size", 0)) for s in spans])
        text = _clean(" ".join(parts))
        if text:
            out.append((pymupdf.Rect(raw["bbox"]), text, size))
    return out


def _merge(rects: list, gap: float, pymupdf) -> list:
    """Union rectangles that touch or sit within ``gap`` points of each other."""
    boxes = [pymupdf.Rect(r) for r in rects]
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                grown = pymupdf.Rect(boxes[i].x0 - gap, boxes[i].y0 - gap, boxes[i].x1 + gap, boxes[i].y1 + gap)
                if grown.intersects(boxes[j]):
                    boxes[i] |= boxes.pop(j)
                    changed = True
                    break
            if changed:
                break
    return boxes


def _area(points) -> float:
    """Shoelace area of a polygon given as (x, y) pairs."""
    total = 0.0
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        total += ax * by - bx * ay
    return abs(total) / 2


def _inside(x: float, y: float, points) -> bool:
    """Even-odd point in polygon."""
    hit = False
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) / (by - ay) * (bx - ax):
            hit = not hit
    return hit


def _path_points(items) -> list[tuple] | None:
    """One continuous outline as (x, y) pairs, curves flattened; None for several separate paths."""
    points: list[tuple] = []
    for item in items:
        kind = item[0]
        if kind == "l":
            segment = [item[1], item[2]]
        elif kind == "c":
            a, b, c, d = item[1:5]
            segment = []
            for step in range(9):
                t = step / 8
                u = 1 - t
                segment.append((u ** 3 * a.x + 3 * u * u * t * b.x + 3 * u * t * t * c.x + t ** 3 * d.x,
                                u ** 3 * a.y + 3 * u * u * t * b.y + 3 * u * t * t * c.y + t ** 3 * d.y))
        else:
            return None
        segment = [(p[0], p[1]) for p in segment]
        if points and abs(points[-1][0] - segment[0][0]) + abs(points[-1][1] - segment[0][1]) > 1.5:
            return None
        points.extend(segment if not points else segment[1:])
        if len(points) > 4000:
            return None
    if len(points) > 1 and abs(points[0][0] - points[-1][0]) + abs(points[0][1] - points[-1][1]) <= 1.5:
        points.pop()
    return points if len(points) >= 3 else None


def _simplify(points: list[tuple], limit: int) -> list[tuple]:
    """Drop the points that change a closed outline least until at most ``limit`` remain."""
    kept = list(points)

    def error(index: int) -> float:
        return _area([kept[index - 1], kept[index], kept[(index + 1) % len(kept)]])

    while len(kept) > 3:
        index = min(range(len(kept)), key=error)
        if len(kept) <= limit and error(index) > 0.6:
            break
        kept.pop(index)
    return kept


def _clip_outlines(page, pymupdf) -> list[tuple]:
    """(bounding box, polygon) of every non-rectangular clipping path, in unrotated page space.

    A PDF that shows a picture in a stepped, round or irregular frame usually draws it through such
    a path, so the visible outline is stated by the file itself; nothing is guessed from pixels.
    """
    try:
        entries = page.get_drawings(extended=True)
    except Exception:
        return []
    if len(entries) > MAX_DRAWINGS:
        return []
    outlines = []
    for entry in entries:
        if entry.get("type") != "clip" or entry.get("scissor") is None:
            continue
        points = _path_points(entry.get("items") or [])
        if points is None:
            continue
        box = pymupdf.Rect(entry["scissor"])
        if box.width >= MIN_SIDE and box.height >= MIN_SIDE:
            outlines.append((box, points))
    return outlines


def _outline_for(image, outlines, bounds):
    """(visible box, polygon or None) of an image drawn through a clipping path."""
    for box, points in outlines:
        shown = box & image & bounds
        if shown.is_empty or shown.get_area() < 0.85 * (box & bounds).get_area() or shown.get_area() < 0.3 * (image & bounds).get_area():
            continue
        clamped = [(min(max(x, shown.x0), shown.x1), min(max(y, shown.y0), shown.y1)) for x, y in points]
        share = _area(clamped) / max(1.0, shown.get_area())
        if 0.2 <= share <= 0.985:
            return shown, _simplify(clamped, MAX_SHAPE_POINTS)
        if share > 0.985:
            return shown, None
    return None


def _shape_to_pdf(page, points, pymupdf) -> list[list[float]]:
    inverse = ~page.transformation_matrix
    out = []
    for x, y in points:
        point = pymupdf.Point(x, y) * inverse
        out.append([round(float(point.x), 2), round(float(point.y), 2)])
    return out


def detect(page, pymupdf) -> list[dict]:
    """Pictures on a page: placed images and clusters of vector drawing."""
    bounds = _unrotated_bounds(page, pymupdf)
    area = max(1.0, bounds.width * bounds.height)

    def usable(box) -> bool:
        return (box.width >= MIN_SIDE and box.height >= MIN_SIDE
                and MIN_AREA_SHARE <= (box.width * box.height) / area <= MAX_AREA_SHARE)

    images = []
    shapes = {}
    digests = {}
    outlines = _clip_outlines(page, pymupdf)
    try:
        for info in page.get_image_info(hashes=True):
            box = pymupdf.Rect(info["bbox"]) & bounds
            if not box.is_empty and usable(box):
                clipped = _outline_for(box, outlines, bounds)
                if clipped is not None and usable(clipped[0]):
                    box = clipped[0]
                    if clipped[1] is not None:
                        shapes[tuple(round(v, 1) for v in box)] = clipped[1]
                if isinstance(info.get("digest"), bytes):
                    digests[tuple(round(v, 1) for v in box)] = info["digest"].hex()
                images.append(box)
    except Exception:
        images = []
    drawings = []
    try:
        paths = page.get_drawings()
        if len(paths) <= MAX_DRAWINGS:
            clusters = page.cluster_drawings(drawings=paths, x_tolerance=MERGE_GAP, y_tolerance=MERGE_GAP)
            for cluster in clusters:
                box = pymupdf.Rect(cluster) & bounds
                if not box.is_empty and usable(box):
                    drawings.append(box)
    except Exception:
        drawings = []
    # Clusters that lie close together (boxes joined by arrows) are one diagram.
    drawings = [box for box in _merge(drawings, MERGE_GAP * 3, pymupdf) if usable(box)]

    blocks = _blocks(page, pymupdf)
    grown = []
    for box in drawings:
        # Axis labels, values and titles sit just outside the strokes: take short text that touches the drawing.
        out = pymupdf.Rect(box)
        reach = pymupdf.Rect(box.x0 - 14, box.y0 - 18, box.x1 + 14, box.y1 + 18)
        for rect, text, _size in blocks:
            if len(text) <= 60 and not _CAPTION.match(text) and reach.intersects(rect) and (rect & reach).get_area() >= 0.5 * rect.get_area():
                out |= rect
        grown.append(out & bounds)

    found = []
    for box in images:  # the same picture drawn twice (a shadow or a second layer) is offered once
        if not any((box & other).get_area() >= 0.95 * max(box.get_area(), other.get_area()) for _kind, other in found):
            found.append(("image", box))
    for box in grown:
        # A drawing that merely frames or underlines a photograph is that photograph.
        overlap = [other for _kind, other in found if (box & other).get_area() >= 0.6 * min(box.get_area(), other.get_area())]
        if not overlap:
            found.append(("drawing", box))
    found.sort(key=lambda item: (round(item[1].y0 / 10), item[1].x0))
    regions = []
    for kind, box in found[:MAX_REGIONS]:
        caption = _caption_for(box, blocks)
        region_found = {"kind": kind, "rect": _to_pdf(page, box), "caption": caption[1] if caption else ""}
        if kind == "image" and tuple(round(v, 1) for v in box) in digests:
            region_found["content"] = digests[tuple(round(v, 1) for v in box)]  # which picture, whatever its place
        shape = shapes.get(tuple(round(v, 1) for v in box)) if kind == "image" else None
        if shape is not None:
            region_found["shape"] = _shape_to_pdf(page, shape, pymupdf)
        regions.append(region_found)
    return regions


def _overlap_x(a, b) -> float:
    return max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))


def _caption_for(box, blocks) -> tuple | None:
    """(rect, text) of the caption: a "Figure 2"-style line near the region, or a short line just under it."""
    best = None
    for rect, text, _size in blocks:
        below = rect.y0 - box.y1
        above = box.y0 - rect.y1
        if _PLACED_CAPTION.match(text):
            # Placed captions often sit beside their pictures rather than under them.
            away = max(box.x0 - rect.x1, rect.x0 - box.x1, 0) + max(box.y0 - rect.y1, rect.y0 - box.y1, 0)
            if away <= 60 and (best is None or 20 + away < best[0]):
                best = (20 + away, rect, text)
            continue
        aligned = _overlap_x(rect, box) >= 0.3 * min(rect.width, box.width)
        if aligned and -4 <= below <= 24 and len(text) <= 420 and _SHARED_CAPTION.search(text):
            if best is None or 10 + max(below, 0) < best[0]:
                best = (10 + max(below, 0), rect, text)
            continue
        if not aligned:
            continue
        if _CAPTION.match(text):
            distance = below if below >= -6 else above if above >= -6 else None
            # A labelled caption may also be the first or last line inside the selection.
            if distance is None and box.contains(rect):
                distance = 0.0
            if distance is not None and distance <= 48 and (best is None or distance < best[0]):
                best = (max(distance, 0.0), rect, text)
        elif -4 <= below <= 16 and len(text) <= 420 and rect.width <= box.width * 1.15:
            score = 60 + below  # only used when no labelled caption exists
            if best is None or score < best[0]:
                best = (score, rect, text)
    return (best[1], best[2][:MAX_CAPTION_CHARS]) if best else None


def _nearby(box, blocks, skip) -> list[tuple]:
    """Text closest to the region (excluding what is inside it and its caption)."""
    scored = []
    for rect, text, _size in blocks:
        if len(text) < 25 or (rect & box).get_area() >= 0.5 * rect.get_area() or (skip is not None and rect == skip):
            continue
        dx = max(box.x0 - rect.x1, rect.x0 - box.x1, 0)
        dy = max(box.y0 - rect.y1, rect.y0 - box.y1, 0)
        scored.append((dy + dx * 1.5, rect.y0, rect, text))
    picked, total = [], 0
    for _score, _y, rect, text in sorted(scored, key=lambda item: (item[0], item[1])):
        if total >= MAX_NEARBY_CHARS:
            break
        text = text[: MAX_NEARBY_CHARS - total]
        picked.append((rect, text))
        total += len(text)
    return sorted(picked, key=lambda item: (item[0].y0, item[0].x0))


def _mask(pixmap, points, pymupdf):
    """Paint everything outside the polygon (given in image pixels) white."""
    sheet = pymupdf.open()
    try:
        page = sheet.new_page(width=pixmap.width, height=pixmap.height)
        page.insert_image(page.rect, pixmap=pixmap)
        shape = page.new_shape()
        shape.draw_rect(page.rect)
        shape.draw_polyline([pymupdf.Point(x, y) for x, y in points + points[:1]])
        shape.finish(fill=(1, 1, 1), color=None, even_odd=True)
        shape.commit()
        return page.get_pixmap(alpha=False)
    finally:
        sheet.close()


def _render(page, clip, long_side: int, pymupdf, *, fmt: str = "png", quality: int = 80, outline=None) -> tuple[bytes, int, int]:
    """Render the displayed-space ``clip`` with its longer side near ``long_side`` pixels."""
    longest = max(clip.width, clip.height)
    zoom = min(long_side / longest, 12.0)
    pixels = clip.width * clip.height * zoom * zoom
    if pixels > MAX_PIXELS:
        zoom *= (MAX_PIXELS / pixels) ** 0.5
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False, annots=False)
    if outline:
        pixmap = _mask(pixmap, [((p.x - clip.x0) * zoom, (p.y - clip.y0) * zoom) for p in outline], pymupdf)
    data = pixmap.tobytes("jpg", jpg_quality=quality) if fmt == "jpg" else pixmap.tobytes("png")
    return data, pixmap.width, pixmap.height


def _measure(box, kind: str, blocks, paths: list, pymupdf) -> dict:
    """What filtering needs to tell a picture from furniture: how much of the region is the page's own
    text (a shaded caption box is mostly text) and, for drawings, how many paths it is made of."""
    area = max(1.0, box.get_area())
    covered = sum((rect & box).get_area() for rect, _text, _size in blocks if rect.intersects(box))
    measured = {"text_share": round(min(1.0, covered / area), 3),
                "aspect": round(max(box.width, box.height) / max(1.0, min(box.width, box.height)), 2)}
    if kind == "drawing":
        grown = pymupdf.Rect(box.x0 - 1, box.y0 - 1, box.x1 + 1, box.y1 + 1)
        measured["strokes"] = sum(1 for path in paths if path.get("rect") is not None and grown.contains(path["rect"]))
    return measured


def _scanned_page(page, bounds, pymupdf) -> bool:
    """A page that is one picture and has no text layer: nothing on it can be found any other way."""
    if len(page.get_text("text").strip()) >= MAX_PAGE_TEXT_FOR_SCAN:
        return False
    try:
        return any((pymupdf.Rect(info["bbox"]) & bounds).get_area() >= SCAN_COVERAGE * bounds.get_area()
                   for info in page.get_image_info())
    except Exception:
        return False


def figures(document, request: dict, pymupdf) -> dict:
    """Every picture in a document with what the page says about it, read in one pass without rendering."""
    count = min(document.page_count, int(request.get("max_pages", 3000)), int(request.get("scan_pages", MAX_SCAN_PAGES)))
    found: list[dict] = []
    scanned = 0
    for number in range(1, count + 1):
        if len(found) >= MAX_FIGURES:
            break
        scanned = number
        try:
            page = document.load_page(number - 1)
            regions = detect(page, pymupdf)
            bounds = _unrotated_bounds(page, pymupdf)
            if not regions:
                if _scanned_page(page, bounds, pymupdf):
                    found.append({"kind": "page", "rect": _to_pdf(page, bounds), "caption": "", "page": number,
                                  "context": "", "inside": "", "area": 1.0, "text_share": 0.0,
                                  "aspect": round(max(bounds.width, bounds.height) / max(1.0, min(bounds.width, bounds.height)), 2)})
                continue
            blocks = _blocks(page, pymupdf)
            try:
                paths = page.get_drawings() if any(item["kind"] == "drawing" for item in regions) else []
            except Exception:
                paths = []
            for item in regions[: MAX_FIGURES - len(found)]:
                box = _from_pdf(page, item["rect"], pymupdf)
                caption = _caption_for(box, blocks)
                around = " ".join(text for _rect, text in _nearby(box, blocks, caption[0] if caption else None))
                inside = " ".join(" ".join(page.get_text("text", clip=box).split()).split())
                found.append({**item, "page": number, "context": around[:600], "inside": inside[:300],
                              "area": round(box.get_area() / max(1.0, bounds.width * bounds.height), 4),
                              **_measure(box, item["kind"], blocks, paths, pymupdf)})
        except Exception:
            continue  # one unreadable page does not lose the others
    return {"ok": True, "figures": found, "pages_scanned": scanned, "page_count": document.page_count}


def crops(document, request: dict, pymupdf) -> dict:
    """Several regions rendered in one pass, for building picture search. A region that cannot be
    rendered is returned as null; the others are not lost with it."""
    wanted = request.get("regions")
    if not isinstance(wanted, list) or len(wanted) > MAX_CROPS:
        return {"ok": False, "error": "region_invalid"}
    long_side = max(MIN_LONG_SIDE, min(MAX_LONG_SIDE, int(request.get("long_side", 512))))
    limit = min(document.page_count, int(request.get("max_pages", 3000)))
    images: list = []
    for item in wanted:
        try:
            number = int(item["page"])
            if not 1 <= number <= limit:
                images.append(None)
                continue
            page = document.load_page(number - 1)
            box = _from_pdf(page, [float(v) for v in item["rect"]], pymupdf) & _unrotated_bounds(page, pymupdf)
            if box.is_empty or box.width < 6 or box.height < 6:
                images.append(None)
                continue
            clip = box * page.rotation_matrix
            clip.normalize()
            clip &= page.rect
            outline = None
            if item.get("shape"):
                outline = [pymupdf.Point(x, y) * page.transformation_matrix * page.rotation_matrix for x, y in item["shape"]]
            data, _width, _height = _render(page, clip, long_side, pymupdf, outline=outline)
            images.append(base64.b64encode(data).decode("ascii"))
        except Exception:
            images.append(None)
    return {"ok": True, "images": images}


def region(page, values, request: dict, pymupdf) -> dict:
    bounds = _unrotated_bounds(page, pymupdf)
    box = _from_pdf(page, values, pymupdf) & bounds
    if box.is_empty or box.width < 6 or box.height < 6:
        return {"ok": False, "error": "region_outside_page"}
    clip = box * page.rotation_matrix
    clip.normalize()
    clip &= page.rect
    long_side = max(MIN_LONG_SIDE, min(MAX_LONG_SIDE, int(request.get("long_side", 1024))))
    polygon = None
    if request.get("shape"):
        polygon = [pymupdf.Point(x, y) * page.transformation_matrix for x, y in request["shape"]]
    displayed = [p * page.rotation_matrix for p in polygon] if polygon else None
    data, width, height = _render(page, clip, long_side, pymupdf, outline=displayed)
    blocks = _blocks(page, pymupdf)
    inside = ""
    try:
        if polygon:
            # Only words inside the outline: text that wraps around an irregular picture is not part of it.
            ring = [(p.x, p.y) for p in polygon]
            lines: dict = {}
            for x0, y0, x1, y1, word, block, line, _number in page.get_text("words", clip=box):
                if _inside((x0 + x1) / 2, (y0 + y1) / 2, ring):
                    lines.setdefault((block, line), []).append(word)
            inside = "\n".join(" ".join(words) for words in lines.values())
        else:
            inside = "\n".join(line for line in (" ".join(part.split()) for part in page.get_text("text", clip=box).splitlines()) if line)
    except Exception:
        pass
    caption = _caption_for(box, blocks)
    nearby = _nearby(box, blocks, caption[0] if caption else None)
    result = {
        "ok": True,
        "rect": _to_pdf(page, box),
        "image": base64.b64encode(data).decode("ascii"),
        "width": width,
        "height": height,
        "text": inside[:MAX_INSIDE_CHARS],
        "caption": caption[1] if caption else "",
        "caption_rect": _to_pdf(page, caption[0]) if caption else None,
        "nearby": [{"text": text, "rect": _to_pdf(page, rect)} for rect, text in nearby],
        "rotation": int(page.rotation),
    }
    if request.get("thumbnail"):
        thumb, tw, th = _render(page, clip, min(THUMB_SIDE, long_side), pymupdf, fmt="jpg", quality=78, outline=displayed)
        result["thumbnail"] = base64.b64encode(thumb).decode("ascii")
        result["thumbnail_size"] = [tw, th]
    return result


def handle(request: dict) -> dict:
    import pymupdf

    try:
        document = pymupdf.open(request["path"], filetype="pdf")
    except Exception:
        return {"ok": False, "error": "unreadable_pdf"}
    try:
        if document.needs_pass and not document.authenticate(""):
            return {"ok": False, "error": "password_protected"}
        if request["mode"] == "figures":
            return figures(document, request, pymupdf)
        if request["mode"] == "crops":
            return crops(document, request, pymupdf)
        if request["mode"] == "metadata":
            details = document.metadata or {}
            return {"ok": True, "author": _clean(str(details.get("author") or ""))[:200]}
        number = int(request["page"])
        if not 1 <= number <= min(document.page_count, int(request.get("max_pages", 3000))):
            return {"ok": False, "error": "page_not_found"}
        page = document.load_page(number - 1)
        if request["mode"] == "regions":
            return {"ok": True, "regions": detect(page, pymupdf)}
        return region(page, [float(v) for v in request["rect"]], request, pymupdf)
    finally:
        document.close()
