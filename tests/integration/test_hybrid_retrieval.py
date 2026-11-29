from __future__ import annotations

from pathlib import Path

from backend.engine import retrieve_hybrid
from backend.engine.context import ContextFormatter
from backend.engine.reranking import CrossEncoderReranker
from backend.config import ResolvedRunConfig
from backend.engine.manifest import build_document_manifest
from backend.experiments import build_run_plan
from tests.support.research_config import research_config
from tests.integration.test_retrieval import (
    QueryImageAdapter,
    QueryTextAdapter,
    make_store,
    write_report,
)


def test_hybrid_retrieval_fuses_each_modality_and_keeps_models_injected(tmp_path: Path):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "document.pdf").write_bytes(b"deterministic source")
    config = ResolvedRunConfig.from_legacy(research_config(pdf_dir=str(pdf_dir), images_dir=str(tmp_path / "images"), database_dir=str(tmp_path / "database"), results_dir=str(tmp_path / "results"), model_comparison_results_dir=str(tmp_path / "model-comparison"), retrieval_results_dir=str(tmp_path / "retrieval-results"), text_k=5, image_k=5, reset_collections_on_start=False, use_reranker=False, use_cross_modal_boost=False))
    plan = build_run_plan(config, build_document_manifest(pdf_dir).content_hash)
    storage = tmp_path / "owned"
    make_store(storage, plan, image=False)
    report = write_report(storage, plan, text_count=2, image_count=0)

    result = retrieve_hybrid(
        "first document",
        plan,
        storage,
        build_report_path=report,
        modalities=("text",),
        text_adapter=QueryTextAdapter(config, []),
        text_k=1,
    )
    assert result.modalities == ("text",)
    assert len(result.text_hits) == 1
    assert result.text_hits[0].record_id == "chunk-1"
    assert result.text_hits[0].rank == 1
    assert result.text_hits[0].document == "first document"
    assert result.text_hits[0].metadata["source"] == "document.pdf"
    assert result.diagnostics["text"]["bm25_only_docs"] >= 0


def test_hybrid_empty_modality_does_not_load_query_adapter(tmp_path: Path):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "document.pdf").write_bytes(b"deterministic source")
    config = ResolvedRunConfig.from_legacy(research_config(pdf_dir=str(pdf_dir), images_dir=str(tmp_path / "images"), database_dir=str(tmp_path / "database"), results_dir=str(tmp_path / "results"), model_comparison_results_dir=str(tmp_path / "model-comparison"), retrieval_results_dir=str(tmp_path / "retrieval-results"), text_k=5, image_k=5, reset_collections_on_start=False, use_reranker=False, use_cross_modal_boost=False))
    plan = build_run_plan(config, build_document_manifest(pdf_dir).content_hash)
    storage = tmp_path / "owned"
    make_store(storage, plan, text=False, image=False)
    report = write_report(storage, plan, text_count=0, image_count=0)

    class MustNotLoad:
        def __init__(self, config):
            self.config = config
            self.model_name = config.text_embed_model

        def embed_query(self, query):
            raise AssertionError("empty modality loaded an adapter")

    result = retrieve_hybrid(
        "query", plan, storage, build_report_path=report,
        modalities=("text",), text_adapter=MustNotLoad(config),
    )
    assert result.text_hits == ()
    assert result.effective_text_k == 0
    assert result.diagnostics["requested_text_k"] == 5


def test_reranking_diagnostics_keep_pre_rerank_candidate_pool_size(tmp_path: Path):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "document.pdf").write_bytes(b"deterministic source")
    config = ResolvedRunConfig.from_legacy(research_config(pdf_dir=str(pdf_dir), images_dir=str(tmp_path / "images"), database_dir=str(tmp_path / "database"), results_dir=str(tmp_path / "results"), model_comparison_results_dir=str(tmp_path / "model-comparison"), retrieval_results_dir=str(tmp_path / "retrieval-results"), text_k=5, image_k=5, rerank_k=1, reset_collections_on_start=False, use_reranker=True, use_cross_modal_boost=False))
    plan = build_run_plan(config, build_document_manifest(pdf_dir).content_hash)
    storage = tmp_path / "owned"
    make_store(storage, plan, image=False)
    report = write_report(storage, plan, text_count=2, image_count=0)

    class FakeRerankerModel:
        def predict(self, pairs):
            return [0.1, 0.9]

    reranker = CrossEncoderReranker(config, loader=lambda _: FakeRerankerModel())
    result = retrieve_hybrid("first document", plan, storage, build_report_path=report, modalities=("text",), text_adapter=QueryTextAdapter(config, []), reranker_adapter=reranker)
    assert result.diagnostics["reranking"] == {"candidate_pool_size": 2, "final_result_count": 1, "enabled": True}
    assert len(result.text_hits) == 1


def test_verified_hybrid_result_formats_into_bounded_evidence_context(tmp_path: Path):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "document.pdf").write_bytes(b"deterministic source")
    config = ResolvedRunConfig.from_legacy(research_config(pdf_dir=str(pdf_dir), images_dir=str(tmp_path / "images"), database_dir=str(tmp_path / "database"), results_dir=str(tmp_path / "results"), model_comparison_results_dir=str(tmp_path / "model-comparison"), retrieval_results_dir=str(tmp_path / "retrieval-results"), text_k=5, image_k=5, max_context_tokens=80, reset_collections_on_start=False, use_reranker=False, use_cross_modal_boost=False))
    plan = build_run_plan(config, build_document_manifest(pdf_dir).content_hash)
    storage = tmp_path / "owned"
    make_store(storage, plan, image=False)
    report = write_report(storage, plan, text_count=2, image_count=0)
    retrieval = retrieve_hybrid("first document", plan, storage, build_report_path=report, modalities=("text",), text_adapter=QueryTextAdapter(config, []), text_k=2)
    context = ContextFormatter(encoder=lambda value: list(range(len(value)))).format(retrieval, plan)
    assert context.query_id == retrieval.query_id
    assert context.index_fingerprint == plan.index_fingerprint
    assert context.document_manifest_hash == plan.document_manifest_hash
    assert context.text_context_tokens <= config.max_context_tokens
    selected_ids = [item.record_id for item in context.selected_text]
    assert selected_ids == [hit.record_id for hit in retrieval.text_hits[:len(selected_ids)]]
