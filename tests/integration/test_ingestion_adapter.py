from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from backend.config import PathContainmentError, ResolvedRunConfig
from backend.engine.ingestion import PdfExtractionResult, extract_pdfs
from backend.engine.manifest import (
    ManifestMismatchError,
    ManifestValidationError,
    build_document_manifest,
)
from backend.experiments import build_run_plan
from tests.support.research_config import research_config
from tests.support.source_loader import load_functions


def make_config(tmp_path: Path, *, images_dir: Path | None = None) -> ResolvedRunConfig:
    image_path = images_dir or (tmp_path / "owned" / "images")
    return ResolvedRunConfig.from_legacy(
        research_config(
            pdf_dir=str(tmp_path / "pdfs"),
            images_dir=str(image_path),
            database_dir=str(tmp_path / "database"),
            results_dir=str(tmp_path / "results"),
            model_comparison_results_dir=str(tmp_path / "model-comparison"),
            retrieval_results_dir=str(tmp_path / "retrieval-results"),
            reset_collections_on_start=False,
        )
    )


def write_pdf(path: Path, text: str, *, with_image: bool = False) -> None:
    import pymupdf

    path.parent.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    if with_image:
        image = Image.new("RGB", (100, 80), "#336699")
        draw = ImageDraw.Draw(image)
        for x in range(0, 100, 10):
            draw.line((x, 0, 99 - x, 79), fill="#f0c040", width=3)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        page.insert_image(pymupdf.Rect(72, 140, 172, 220), stream=buffer.getvalue())
    document.save(path)
    document.close()


def normalize_paths(value, roots: list[Path]):
    if isinstance(value, dict):
        return {key: normalize_paths(item, roots) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_paths(item, roots) for item in value]
    if isinstance(value, str):
        for root in roots:
            root_text = str(root)
            if value.startswith(root_text):
                return "<image-root>" + value[len(root_text):]
    return value


def research_loading(pdf_dir: Path, images_dir: Path, config: ResolvedRunConfig):
    import numpy as np
    import pymupdf

    selected = load_functions(
        "is_low_variance", "is_mostly_white", "is_extreme_aspect_ratio", "loading_pdf",
        globals_override={
            "np": np,
            "pymupdf": pymupdf,
            "Path": Path,
            "cfg": config,
            "LOGGER": type("Logger", (), {
                "info": lambda *args, **kwargs: None,
                "warning": lambda *args, **kwargs: None,
                "error": lambda *args, **kwargs: None,
                "debug": lambda *args, **kwargs: None,
            })(),
            "traceback": __import__("traceback"),
        },
    )
    return selected["loading_pdf"](str(pdf_dir), str(images_dir))


def test_empty_input_directory_has_explicit_empty_result(tmp_path):
    config = make_config(tmp_path)
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    result = extract_pdfs(config, pdf_dir, tmp_path / "owned")
    assert result == PdfExtractionResult(
        pages=[],
        successful_files=[],
        failed_files=[],
        manifest_hash=build_document_manifest(pdf_dir).content_hash,
    )
    assert (tmp_path / "owned" / "snapshots").is_dir()
    assert not (tmp_path / "owned" / "images").exists()


def test_real_pdf_extraction_matches_research_pages_and_image_metadata(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    write_pdf(pdf_dir / "b.pdf", "B document contains enough deterministic text.", with_image=True)
    write_pdf(pdf_dir / "nested" / "a.pdf", "A document contains enough deterministic text.")
    config = make_config(tmp_path)
    research_images = tmp_path / "research-images"
    expected = research_loading(pdf_dir, research_images, config)

    result = extract_pdfs(config, pdf_dir, tmp_path / "owned")
    actual = normalize_paths(result.pages, [research_images, tmp_path / "owned" / "images"])
    expected_normalized = normalize_paths(expected, [research_images])

    assert actual == expected_normalized
    assert result.successful_files == ["b.pdf", "a.pdf"]
    assert result.failed_files == []
    assert result.manifest_hash == build_document_manifest(pdf_dir).content_hash
    assert result.pages[0]["source"] == "b.pdf"
    assert result.pages[1]["source"] == "a.pdf"
    assert result.pages[0]["images"][0]["page"] == 1
    assert Path(result.pages[0]["images"][0]["path"]).is_relative_to(tmp_path / "owned")


def test_minimum_text_length_and_resource_cleanup_are_preserved(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    document_path = pdf_dir / "short-and-long.pdf"
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "tiny")
    page.insert_text((72, 150), "This is a sufficiently long deterministic text block.")
    document.save(document_path)
    document.close()

    result = extract_pdfs(make_config(tmp_path), pdf_dir, tmp_path / "owned")
    blocks = result.pages[0]["text_blocks"]
    assert [block["text"] for block in blocks] == [
        "This is a sufficiently long deterministic text block."
    ]
    document_path.unlink()


def test_corrupt_pdf_is_reported_without_discarding_other_files(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    write_pdf(pdf_dir / "good.pdf", "A valid PDF with enough deterministic text.")
    (pdf_dir / "bad.pdf").write_bytes(b"not a PDF")

    result = extract_pdfs(make_config(tmp_path), pdf_dir, tmp_path / "owned")
    assert result.successful_files == ["good.pdf"]
    assert len(result.failed_files) == 1
    assert result.failed_files[0]["source"] == "bad.pdf"
    assert result.failed_files[0]["error_type"]
    assert any(page["source"] == "good.pdf" for page in result.pages)


def test_image_output_must_remain_under_owned_storage_root(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    write_pdf(pdf_dir / "document.pdf", "A valid PDF with enough deterministic text.")
    config = make_config(tmp_path, images_dir=tmp_path / "outside-images")
    with pytest.raises(PathContainmentError):
        extract_pdfs(config, pdf_dir, tmp_path / "owned")
    assert not (tmp_path / "outside-images").exists()


@pytest.mark.parametrize("layout", ["equal", "storage-child", "source-child"])
def test_extraction_rejects_overlapping_source_and_storage_before_side_effects(tmp_path, layout):
    if layout == "equal":
        pdf_dir = tmp_path / "pdfs"
        write_pdf(pdf_dir / "document.pdf", "A valid PDF with enough deterministic text.")
        storage = pdf_dir
    elif layout == "storage-child":
        pdf_dir = tmp_path / "pdfs"
        write_pdf(pdf_dir / "document.pdf", "A valid PDF with enough deterministic text.")
        storage = pdf_dir / "owned"
    else:
        storage = tmp_path / "owned"
        pdf_dir = storage / "pdfs"
        write_pdf(pdf_dir / "document.pdf", "A valid PDF with enough deterministic text.")

    with pytest.raises(PathContainmentError, match="must be disjoint"):
        extract_pdfs(make_config(tmp_path), pdf_dir, storage)
    assert not (storage / "snapshots").exists()


def test_image_output_inside_current_snapshot_is_rejected_before_storage_creation(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    write_pdf(pdf_dir / "document.pdf", "A valid PDF with enough deterministic text.")
    storage = tmp_path / "owned"
    manifest = build_document_manifest(pdf_dir)
    config = make_config(
        tmp_path,
        images_dir=storage / "snapshots" / manifest.content_hash / "images",
    )

    with pytest.raises(PathContainmentError, match="reserved snapshot namespace"):
        extract_pdfs(config, pdf_dir, storage)
    assert not storage.exists()


def test_stem_that_enters_snapshot_namespace_is_rejected_before_side_effects(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    write_pdf(pdf_dir / "snapshots.pdf", "A valid PDF with enough deterministic text.")
    storage = tmp_path / "owned"
    config = make_config(tmp_path, images_dir=Path("."))

    with pytest.raises(PathContainmentError, match="reserved snapshot namespace"):
        extract_pdfs(config, pdf_dir, storage)
    assert not storage.exists()


def test_verified_run_plan_is_the_execution_boundary(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    write_pdf(pdf_dir / "planned.pdf", "A planned PDF with enough deterministic text.")
    config = make_config(tmp_path)
    manifest = build_document_manifest(pdf_dir)
    plan = build_run_plan(config, manifest.content_hash)
    result = extract_pdfs(plan, pdf_dir, tmp_path / "owned")
    assert result.successful_files == ["planned.pdf"]
    assert result.failed_files == []
    assert result.manifest_hash == manifest.content_hash


@pytest.mark.parametrize("change", ["modify", "add", "remove", "rename"])
def test_run_plan_manifest_mismatch_fails_before_snapshot_or_image_side_effects(tmp_path, change):
    pdf_dir = tmp_path / "pdfs"
    original = pdf_dir / "planned.pdf"
    write_pdf(original, "A planned PDF with enough deterministic text.", with_image=True)
    config = make_config(tmp_path)
    manifest = build_document_manifest(pdf_dir)
    plan = build_run_plan(config, manifest.content_hash)

    if change == "modify":
        write_pdf(original, "A changed PDF with enough deterministic text.", with_image=True)
    elif change == "add":
        write_pdf(pdf_dir / "new.pdf", "A newly added PDF with enough deterministic text.")
    elif change == "remove":
        original.unlink()
    else:
        original.rename(pdf_dir / "renamed.pdf")

    storage = tmp_path / "owned"
    with pytest.raises(ManifestMismatchError, match="document_manifest_hash"):
        extract_pdfs(plan, pdf_dir, storage)
    assert not storage.exists()


def test_duplicate_casefolded_stems_are_rejected_before_snapshot_creation(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    write_pdf(pdf_dir / "one" / "Report.pdf", "First report with enough deterministic text.")
    write_pdf(pdf_dir / "two" / "report.pdf", "Second report with enough deterministic text.")
    config = make_config(tmp_path)
    with pytest.raises(ManifestValidationError, match="duplicate PDF stems"):
        extract_pdfs(config, pdf_dir, tmp_path / "owned")
    assert not (tmp_path / "owned").exists()


def test_extraction_uses_staged_bytes_after_manifest_verification(tmp_path, monkeypatch):
    import backend.engine.ingestion as ingestion

    pdf_dir = tmp_path / "pdfs"
    source_pdf = pdf_dir / "stable.pdf"
    write_pdf(source_pdf, "Original staged PDF with enough deterministic text.")
    config = make_config(tmp_path)
    real_stage = ingestion.stage_document_snapshot

    def stage_then_mutate(input_dir, manifest, storage_root):
        snapshot = real_stage(input_dir, manifest, storage_root)
        source_pdf.write_bytes(b"mutated after snapshot")
        return snapshot

    monkeypatch.setattr(ingestion, "stage_document_snapshot", stage_then_mutate)
    result = extract_pdfs(config, pdf_dir, tmp_path / "owned")
    assert result.successful_files == ["stable.pdf"]
    assert result.pages[0]["text_blocks"][0]["text"] == (
        "Original staged PDF with enough deterministic text."
    )


def test_import_does_not_expose_research_global_or_create_repository_data():
    import backend.engine.ingestion as ingestion

    assert not hasattr(ingestion, "cfg")
    assert not Path("data-local").exists()


@pytest.mark.parametrize("mode,format,expected_mode", [("CMYK", "JPEG", "RGB"), ("RGBA", "PNG", "RGBA")])
def test_extracts_cmyk_and_masked_color_images(tmp_path, mode, format, expected_mode):
    import pymupdf

    config = make_config(tmp_path)
    source = tmp_path / "pdfs"
    source.mkdir()
    image = Image.new(mode, (160, 140))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 79, 139), fill=(40, 150, 40, 120))
    draw.rectangle((80, 0, 159, 139), fill=(120, 75, 185, 220))
    data = io.BytesIO()
    image.save(data, format=format)
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "This source contains text and a color figure.")
        page.insert_image(pymupdf.Rect(72, 140, 232, 280), stream=data.getvalue())
        document.save(source / "figure.pdf")
    result = extract_pdfs(config, source, tmp_path / "owned")
    assert result.image_omissions == []
    assert len(result.pages[0]["images"]) == 1
    with Image.open(result.pages[0]["images"][0]["path"]) as decoded:
        assert decoded.mode == expected_mode
    if mode == "CMYK":
        legacy = research_loading(source, tmp_path / "legacy-images", config)
        assert "color figure" in legacy[0]["text_blocks"][0]["text"]


def test_encrypted_pdf_is_reported_and_other_text_survives(tmp_path):
    import pymupdf

    source = tmp_path / "pdfs"
    write_pdf(source / "readable.pdf", "This readable PDF remains available.")
    with pymupdf.open() as document:
        document.new_page()
        document.save(source / "encrypted.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256,
                      owner_pw="owner-fixture", user_pw="user-fixture")
    result = extract_pdfs(make_config(tmp_path), source, tmp_path / "owned")
    assert result.successful_files == ["readable.pdf"]
    assert [row["source"] for row in result.failed_files] == ["encrypted.pdf"]
    assert result.pages[0]["text_blocks"][0]["text"].startswith("This readable PDF")


def test_image_decode_error_is_structured_and_keeps_text(tmp_path, monkeypatch):
    import pymupdf

    source = tmp_path / "pdfs"
    write_pdf(source / "figure.pdf", "The PDF text is independent of its figure.", with_image=True)
    original = pymupdf.Pixmap

    def fail_one_decode(*args, **kwargs):
        if len(args) == 2 and isinstance(args[0], pymupdf.Document):
            raise ValueError("fixture image decode failed")
        return original(*args, **kwargs)

    monkeypatch.setattr(pymupdf, "Pixmap", fail_one_decode)
    result = extract_pdfs(make_config(tmp_path), source, tmp_path / "owned")
    assert result.failed_files == []
    assert result.image_omission_count == 1
    assert result.image_omissions == [
        {"source": "figure.pdf", "page": 1, "image": 0, "code": "image_extraction_failed"},
    ]
    assert "independent of its figure" in result.pages[0]["text_blocks"][0]["text"]
