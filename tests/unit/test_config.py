from __future__ import annotations

from dataclasses import fields
from pathlib import Path

import pytest

from backend.config import ResolvedRunConfig
from notebooks.config import Config
from tests.support.research_config import RESEARCH_BASELINE, research_config


def temporary_config(tmp_path: Path) -> Config:
    return Config(
        pdf_dir=str(tmp_path / "pdf"),
        images_dir=str(tmp_path / "images"),
        database_dir=str(tmp_path / "database"),
        results_dir=str(tmp_path / "results"),
        model_comparison_results_dir=str(tmp_path / "model-comparison"),
        retrieval_results_dir=str(tmp_path / "retrieval-results"),
    )


def test_live_research_defaults_are_a_valid_typed_configuration():
    # notebooks/config.py holds the owner's working settings, so its exact
    # values are not pinned here. They must still form a valid configuration
    # and keep every field that the pinned baseline (and history) relies on.
    config = Config()
    names = {field.name for field in fields(Config)}

    assert set(RESEARCH_BASELINE) <= names
    assert {"pdf_dir", "database_dir", "retrieval_mode", "llm_model"}.issubset(names)
    ResolvedRunConfig.from_legacy(config)


def test_pinned_research_baseline_reproduces_the_committed_defaults():
    config = research_config()

    assert config.retrieval_mode == "hybrid"
    assert config.bm25_weight == 0.5
    assert config.semantic_weight == 0.5
    assert config.chunk_max_tokens == 384
    assert config.chunk_overlap_tokens == 128
    assert config.max_context_tokens == 1024
    assert config.llm_max_tokens == 384
    assert config.reset_collections_on_start is True
    assert config.llm_models == ["gemma4:e2b"]
    assert config.text_k == 10
    assert config.rerank_k == 5
    assert config.llm_think_mode is False


def test_valid_configuration_creates_only_explicit_temporary_directories(tmp_path):
    config = temporary_config(tmp_path)
    config.validate()

    configured_paths = tuple(Path(path) for path in (
        config.pdf_dir,
        config.images_dir,
        config.database_dir,
        config.results_dir,
        config.model_comparison_results_dir,
        config.retrieval_results_dir,
    ))
    assert all(path.is_dir() for path in configured_paths)
    assert all(path.is_relative_to(tmp_path) for path in configured_paths)


def test_research_reset_default_is_recorded_without_adopting_it_for_production():
    # This is the existing research default. The future workbench must choose
    # an explicit, non-destructive policy; this phase does not change Config.
    assert Config().reset_collections_on_start is True


@pytest.mark.parametrize("field,value", [
    ("retrieval_mode", "invalid"),
    ("retrieval_mode", "dense"),
])
def test_invalid_retrieval_mode_is_rejected(tmp_path, field, value):
    config = temporary_config(tmp_path)
    setattr(config, field, value)

    with pytest.raises(ValueError, match="retrieval_mode"):
        config.validate()


def test_hybrid_weight_sum_is_validated(tmp_path):
    config = temporary_config(tmp_path)
    config.bm25_weight = 0.8
    config.semantic_weight = 0.3

    with pytest.raises(ValueError, match="sum to 1.0"):
        config.validate()


def test_top_k_relationship_is_validated(tmp_path):
    config = temporary_config(tmp_path)
    config.text_k = 4
    config.rerank_k = 5

    with pytest.raises(ValueError, match="text_k"):
        config.validate()


def test_filtering_dependency_is_validated(tmp_path):
    config = temporary_config(tmp_path)
    config.use_filtering = False
    config.use_percentile_filtering = True

    with pytest.raises(ValueError, match="use_percentile_filtering"):
        config.validate()


def test_reranker_weights_are_validated(tmp_path):
    config = temporary_config(tmp_path)
    config.reranker_ce_weight = 0.5

    with pytest.raises(ValueError, match="reranker_ce_weight"):
        config.validate()


def test_bm25_signal_weights_are_validated(tmp_path):
    config = temporary_config(tmp_path)
    config.bm25_signal_max_weight = 0.5

    with pytest.raises(ValueError, match="BM25 signal weights"):
        config.validate()
