from pathlib import Path

import pytest

from backend.product import chunking
from backend.product.layout import Block, reading_order


ROOT = Path(__file__).resolve().parents[2]


def texts(blocks):
    return [block.text for block in blocks]


def test_two_columns_read_column_by_column_even_when_paragraph_gaps_align():
    # Paragraph gaps at the same height in both columns must not interleave them.
    blocks = [
        Block(50, 100, 290, 140, "L1"), Block(50, 160, 290, 200, "L2"),
        Block(320, 100, 560, 140, "R1"), Block(320, 160, 560, 200, "R2"),
    ]
    assert texts(reading_order(blocks, 612, 792)) == ["L1", "L2", "R1", "R2"]


def test_full_width_title_and_footer_separate_column_sections():
    blocks = [
        Block(50, 40, 560, 70, "Title"),
        Block(50, 100, 290, 300, "Left"), Block(320, 90, 560, 300, "Right"),
        Block(50, 330, 560, 360, "Wide figure caption"),
        Block(50, 380, 290, 600, "Left 2"), Block(320, 380, 560, 600, "Right 2"),
        Block(50, 760, 560, 775, "Footer"),
    ]
    assert texts(reading_order(blocks, 612, 792)) == ["Title", "Left", "Right", "Wide figure caption", "Left 2", "Right 2", "Footer"]


def test_column_that_starts_lower_beside_a_figure_still_follows_its_neighbour():
    blocks = [
        Block(320, 50, 560, 200, "Right top continues"),
        Block(50, 210, 290, 700, "Left body"),
        Block(320, 205, 560, 700, "Right body"),
        Block(50, 760, 560, 775, "Footer"),
    ]
    order = texts(reading_order(blocks, 612, 792))
    assert order.index("Left body") < order.index("Right top continues") < order.index("Right body")


def test_single_column_keeps_top_to_bottom_order():
    blocks = [Block(72, 100 + 30 * i, 540, 120 + 30 * i, f"P{i}") for i in range(6)]
    assert texts(reading_order(list(reversed(blocks)), 612, 792)) == [f"P{i}" for i in range(6)]


def test_rotated_text_is_ordered_in_its_own_reading_direction():
    # Text reading bottom-to-top (rotated 90 degrees): lines advance left-to-right on the page.
    blocks = [Block(100 + 40 * i, 100, 120 + 40 * i, 700, f"Line {i}", 0.0, -1.0) for i in range(4)]
    assert texts(reading_order(list(reversed(blocks)), 612, 792)) == [f"Line {i}" for i in range(4)]


def test_real_two_column_pdf_keeps_sentences_together():
    from backend.product.sandbox import run_worker

    result = run_worker({"path": str(ROOT / "data/pdf/mars-science-laboratory.pdf"), "max_pages": 50},
                        temp_dir=ROOT / ".local-temp" / "pytest-worker", timeout=120, memory_limit=2 * 1024 ** 3)
    page = " ".join(block["text"] for block in result["pages"][1]["blocks"])
    assert "Yellowknife Bay” to investigate an ancient river" in page
    assert "only 80 million years. In July 2013" in page


def test_passages_respect_size_limits_and_page_boundaries():
    words = " ".join(f"word{i}." for i in range(1000))
    pages = [{"page": 1, "blocks": [{"text": words, "rect": [0, 0, 10, 10]}]},
             {"page": 2, "blocks": [{"text": "Short page two.", "rect": [0, 0, 5, 5]}]}]
    passages = chunking.chunk_document(pages)
    assert all(p.words <= chunking.MAX_WORDS + chunking.OVERLAP_WORDS for p in passages)
    assert {p.page for p in passages} == {1, 2}
    page_one = " ".join(p.text for p in passages if p.page == 1)
    assert all(f"word{i}." in page_one for i in (0, 500, 999))  # nothing dropped


def test_identical_text_on_one_page_produces_separate_passages():
    blocks = [{"text": "Figure 1: Same caption.", "rect": [0, 0, 10, 10]}, {"text": "x " * 200, "rect": [0, 20, 10, 30]},
              {"text": "Figure 1: Same caption.", "rect": [0, 40, 10, 50]}]
    passages = chunking.chunk_page(1, blocks)
    assert sum(p.text.count("Figure 1: Same caption.") for p in passages) >= 2


def test_line_boxes_merge_into_paragraph_regions_but_columns_do_not():
    lines = [[50, 700 - 14 * i, 290, 712 - 14 * i] for i in range(5)]
    assert len(chunking.merge_rects(lines)) == 1
    two_columns = [[50, 700, 290, 712], [320, 700, 560, 712]]
    assert len(chunking.merge_rects(two_columns)) == 2


@pytest.mark.parametrize("text", ["<|endoftext|> literal token", "日本語のテキストです。これは二番目の文です。"])
def test_unusual_text_is_kept_literally(text):
    passages = chunking.chunk_page(1, [{"text": text, "rect": [0, 0, 1, 1]}])
    assert passages[0].text == text
