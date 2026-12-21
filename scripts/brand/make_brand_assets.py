"""Generate the RAG-PDF brand assets from one geometry.

The mark is a folio: a page with its corner folded, and one line run over by a
highlighter that slips past the page's edge, the moment a passage becomes
evidence. Geometry lives on a 32-unit grid and matches the interface's
`ui/Logo.tsx`; every asset (favicon, touch icons, repository artwork) is drawn
from the numbers below.

    python scripts/brand/make_brand_assets.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = ROOT / "frontend" / "public"
BRAND = ROOT / "docs" / "brand"

INK = "#18181b"
PAPER = "#ffffff"
NIGHT_INK = "#ededf0"
NIGHT_PAPER = "#19191c"
HIGHLIGHTER = "#d9f04a"

# 32-unit grid (the same paths as ui/Logo.tsx).
SHEET = "M8.2 3.6H19.4L25.4 9.6V26.8A1.6 1.6 0 0 1 23.8 28.4H8.2A1.6 1.6 0 0 1 6.6 26.8V5.2A1.6 1.6 0 0 1 8.2 3.6Z"
FOLD = "M19.4 3.6V8A1.6 1.6 0 0 0 21 9.6H25.4"
STROKE = (9.2, 17.2, 28.6)  # the highlighter: x from, y, x to; 5.4 units thick, round ends
LINES = [(10.4, 12.4, 18.6), (10.4, 17.2, 21.4), (10.4, 22.0, 16.8)]
# Simplified for 16 px: the page, its fold and the highlighter, without the thin lines.
SHEET_POINTS = [(8.2, 3.6), (19.4, 3.6), (25.4, 9.6), (25.4, 28.4), (6.6, 28.4), (6.6, 3.6)]
FOLD_POINTS = [(19.4, 3.6), (19.4, 9.6), (25.4, 9.6)]


def mark_svg(ink: str, paper: str, *, adaptive: bool = False, size: int | None = None, small: bool = False) -> str:
    dims = f' width="{size}" height="{size}"' if size else ""
    style = ""
    if adaptive:
        # Favicons follow the browser's theme.
        style = (f"<style>.i{{stroke:{INK}}}.p{{fill:{PAPER}}}@media (prefers-color-scheme:dark)"
                 f"{{.i{{stroke:{NIGHT_INK}}}.p{{fill:{NIGHT_PAPER}}}}}</style>")
        ink_attr, paper_attr = ' class="i"', ' class="p i"'
    else:
        ink_attr, paper_attr = f' stroke="{ink}"', f' fill="{paper}" stroke="{ink}"'
    width = "2.6" if small else "1.9"
    body = (f'<path{paper_attr} stroke-width="{width}" stroke-linejoin="round" d="{SHEET}"/>'
            f'<path fill="none"{ink_attr} stroke-width="{width}" stroke-linejoin="round" stroke-linecap="round" d="{FOLD}"/>'
            f'<path fill="none" stroke="{HIGHLIGHTER}" stroke-width="{6.4 if small else 5.4}" stroke-linecap="round" '
            f'd="M{STROKE[0]} {STROKE[1]}H{STROKE[2]}"/>')
    if not small:
        body += "".join(f'<path fill="none"{ink_attr} stroke-width="1.9" stroke-linecap="round" d="M{x0} {y}H{x1}"/>' for x0, y, x1 in LINES)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"{dims} role="img" aria-label="RAG-PDF">'
            f"{style}{body}</svg>\n")


def inner(ink: str, paper: str) -> str:
    return mark_svg(ink, paper).split('aria-label="RAG-PDF">', 1)[1].rsplit("</svg>", 1)[0]


def lockup_svg(ink: str, paper: str) -> str:
    # The wordmark is set in the interface face with a system fallback, so it renders anywhere.
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 196 40" width="392" height="80" role="img" aria-label="RAG-PDF">'
        f'<g transform="translate(2 4)">{inner(ink, paper)}</g>'
        f'<text x="44" y="27.5" fill="{ink}" font-family="Instrument Sans, Segoe UI, Helvetica Neue, Arial, sans-serif" '
        'font-size="21" font-weight="650" letter-spacing="-0.4">RAG-PDF</text></svg>\n')


def raster(size: int, *, tile: bool) -> Image.Image:
    """The mark as pixels, drawn 8x larger then reduced for clean edges."""
    big = size * 8
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    ink, paper = (NIGHT_INK, NIGHT_PAPER) if tile else (INK, PAPER)
    if tile:
        draw.rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * 0.22), fill=NIGHT_PAPER)
        inset = 0.12
        scale = big * (1 - 2 * inset) / 32
        offset = big * inset
    else:
        scale = big / 32
        offset = 0
    small = size < 64 and not tile
    pt = lambda points: [(offset + x * scale, offset + y * scale) for x, y in points]  # noqa: E731
    line = max(1, int((2.6 if small else 1.9) * scale))
    draw.polygon(pt(SHEET_POINTS), fill=paper)
    draw.line(pt(SHEET_POINTS + [SHEET_POINTS[0]]), fill=ink, width=line, joint="curve")
    draw.line(pt(FOLD_POINTS), fill=ink, width=line, joint="curve")
    x0, y, x1 = STROKE
    thick = (6.4 if small else 5.4) * scale
    draw.line(pt([(x0, y), (x1, y)]), fill=HIGHLIGHTER, width=int(thick))
    for cx in (x0, x1):
        cx_, cy_ = pt([(cx, y)])[0]
        draw.ellipse([cx_ - thick / 2, cy_ - thick / 2, cx_ + thick / 2, cy_ + thick / 2], fill=HIGHLIGHTER)
    if not small:
        for lx0, ly, lx1 in LINES:
            draw.line(pt([(lx0, ly), (lx1, ly)]), fill=ink, width=line)
    return image.resize((size, size), Image.LANCZOS)


def windows_icon() -> None:
    sizes = (16, 20, 24, 32, 40, 48, 64, 80, 96, 128, 256)
    icons = [raster(size, tile=False) for size in sizes]
    icons[-1].save(PUBLIC / "favicon.ico", sizes=[icon.size for icon in icons], append_images=icons[:-1])


def main() -> None:
    BRAND.mkdir(parents=True, exist_ok=True)
    (PUBLIC / "favicon.svg").write_text(mark_svg(INK, PAPER, adaptive=True), encoding="utf-8", newline="\n")
    (BRAND / "mark.svg").write_text(mark_svg(INK, PAPER, size=128), encoding="utf-8", newline="\n")
    (BRAND / "mark-on-dark.svg").write_text(mark_svg(NIGHT_INK, NIGHT_PAPER, size=128), encoding="utf-8", newline="\n")
    (BRAND / "lockup.svg").write_text(lockup_svg(INK, PAPER), encoding="utf-8", newline="\n")
    (BRAND / "lockup-on-dark.svg").write_text(lockup_svg(NIGHT_INK, NIGHT_PAPER), encoding="utf-8", newline="\n")
    windows_icon()
    raster(180, tile=True).save(PUBLIC / "apple-touch-icon.png")
    raster(512, tile=True).save(PUBLIC / "icon-512.png")
    raster(512, tile=True).save(BRAND / "app-icon-512.png")
    print("brand assets written")


if __name__ == "__main__":
    main()
