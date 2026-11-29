"""Pinned research configuration for tests.

``notebooks/config.py`` holds the owner's working research settings and is
expected to change (model, chunk size, retrieval depth, sampling). Tests that
exercise workbench *behaviour* must not inherit those personal choices, so they
build configurations from this versioned baseline instead of ``Config()``.

The baseline is the committed ``notebooks/config.py`` defaults at
``RESEARCH_BASELINE_SOURCE`` (path fields excluded; tests always pass their own
directories). Fields added to ``Config`` after that commit keep their current
defaults, so the helper keeps working when the owner adds settings, while every
historical field is fixed. Only tests that check the live defaults themselves
(``tests/unit/test_config.py``, ``tests/unit/test_typed_config.py``) use
``Config()`` directly.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any, Mapping

from notebooks.config import Config


RESEARCH_BASELINE_VERSION = "1"
RESEARCH_BASELINE_SOURCE = "notebooks/config.py @ 7b0fb321b0fe1fb8d22a0ac3a58c9efc2d005962"

RESEARCH_BASELINE: Mapping[str, Any] = {
    'reset_collections_on_start': True,
    'metrics_verbose': True,
    'llm_retries': 2,
    'llm_retry_backoff_sec': 1.0,
    'llm_fail_fast': False,
    'text_embed_model': 'BAAI/bge-large-en-v1.5',
    'image_embed_model': 'ViT-L-14',
    'image_embed_pretrained': 'laion2b_s32b_b82k',
    'reranker_model': 'cross-encoder/ms-marco-MiniLM-L-12-v2',
    'llm_model': 'gemma4:e2b',
    'llm_models': ['gemma4:e2b'],
    'tiktoken_encoding': 'cl100k_base',
    'chunk_max_tokens': 384,
    'chunk_overlap_tokens': 128,
    'chunk_max_vertical_gap': 60,
    'chunk_min_text_len': 20,
    'text_embed_batch_size': 64,
    'image_embed_batch_size': 8,
    'text_collection_name': 'vector_text',
    'image_collection_name': 'vector_image',
    'text_k': 10,
    'image_k': 5,
    'rerank_k': 5,
    'rrf_k_constant': 20,
    'bm25_weight': 0.5,
    'semantic_weight': 0.5,
    'adaptive_weights_keyword': (0.7, 0.3),
    'adaptive_weights_semantic': (0.2, 0.8),
    'adaptive_weights_balanced_strong_bm25': (0.5, 0.5),
    'adaptive_weights_balanced_weak_bm25': (0.3, 0.7),
    'bm25_strong_max_score_threshold': 10.0,
    'bm25_strong_std_threshold': 2.0,
    'bm25_weak_max_score_threshold': 3.0,
    'image_caption_image_weight': 0.8,
    'max_text_chunks': 3,
    'max_context_tokens': 1024,
    'max_images': 1,
    'text_distance_threshold': 1.0,
    'image_distance_threshold': 0.75,
    'use_filtering': True,
    'use_percentile_filtering': True,
    'percentile_cutoff': 80,
    'llm_temperature': 0.25,
    'llm_max_tokens': 384,
    'llm_think_mode': False,
    'retrieval_mode': 'hybrid',
    'use_reranker': True,
    'adaptive_weighting': True,
    'use_weighted_fusion': False,
    'rouge_top_k_chunks': 5,
    'top_k_accuracy_k': 5,
    'reranker_ce_weight': 0.65,
    'reranker_fused_weight': 0.3,
    'reranker_boost_weight': 0.05,
    'use_cross_modal_boost': True,
    'cross_modal_max_boost': 0.3,
    'cross_modal_boost_per_overlap': 0.1,
    'bm25_signal_max_weight': 0.6,
    'bm25_signal_std_weight': 0.4,
    'bm25_signal_spec_weight': 0.0,
    'bm25_signal_lex_weight': 0.0,
    'img_variance_threshold': 10,
    'img_white_pixel_threshold': 240,
    'img_white_ratio_threshold': 0.95,
    'img_min_width': 50,
    'img_min_height': 50,
    'img_min_aspect_ratio': 0.1,
    'img_max_aspect_ratio': 10.0,
}


def research_values(**overrides: Any) -> dict[str, Any]:
    """Return baseline values for the fields ``Config`` defines, plus overrides."""

    names = {field.name for field in fields(Config)}
    unknown = set(overrides) - names
    if unknown:
        raise TypeError(f"unknown Config fields: {sorted(unknown)}")
    values = {
        name: (list(value) if isinstance(value, list) else value)
        for name, value in RESEARCH_BASELINE.items()
        if name in names
    }
    values.update(overrides)
    return values


def research_config(**overrides: Any) -> Config:
    """Build a research ``Config`` from the pinned baseline (see module docstring)."""

    return Config(**research_values(**overrides))
