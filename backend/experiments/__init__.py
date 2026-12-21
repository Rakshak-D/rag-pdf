"""Expose experiment contracts without importing tracing during engine initialization."""
from importlib import import_module

_MODULES = {
    "RUN_PLAN_SCHEMA_VERSION": "run_plan",
    "RunPlan": "run_plan",
    "RunPlanIntegrityError": "run_plan",
    "build_run_plan": "run_plan",
    "QueryTrace": "tracing",
    "TraceContext": "tracing",
    "TraceEvidence": "tracing",
    "TraceFailure": "tracing",
    "TraceGeneration": "tracing",
    "TraceStageTiming": "tracing",
    "TraceContractError": "tracing",
    "build_query_trace": "tracing",
    "build_failed_query_trace": "tracing",
    "compute_trace_fingerprint": "tracing",
    "verify_trace_fingerprint": "tracing",
    "EVALUATION_SCHEMA_VERSION": "evaluation",
    "EvaluationContractError": "evaluation",
    "EvaluationReport": "evaluation",
    "MetricAggregate": "evaluation",
    "MetricObservation": "evaluation",
    "build_evaluation_report": "evaluation",
    "compute_evaluation_fingerprint": "evaluation",
    "verify_evaluation_fingerprint": "evaluation",
    "BenchmarkCase": "benchmark",
    "BenchmarkSuite": "benchmark",
    "BenchmarkContractError": "benchmark",
    "EvaluationCaseOutcome": "evaluation_runner",
    "EvaluationRunResult": "evaluation_runner",
    "EvaluationRunner": "evaluation_runner",
    "EvaluationRunnerError": "evaluation_runner",
    "ABLATION_SCHEMA_VERSION": "ablation_plans",
    "AblationPlan": "ablation_plans",
    "AblationPlanError": "ablation_plans",
    "AblationVariantPlan": "ablation_plans",
    "build_ablation_plan": "ablation_plans",
    "create_ablation_plan": "ablation_plans",
    "load_ablation_plan": "ablation_plans",
    "ABLATION_EXECUTION_SCHEMA_VERSION": "ablation_runner",
    "AblationExecutionError": "ablation_runner",
    "AblationMetricComparison": "ablation_runner",
    "AblationRunResult": "ablation_runner",
    "AblationRunner": "ablation_runner",
    "AblationVariantResult": "ablation_runner",
    "SERIALIZATION_SCHEMA_VERSION": "serialization",
    "SerializationError": "serialization",
    "deserialize_ablation_result": "serialization",
    "deserialize_evaluation_result": "serialization",
    "serialize_ablation_result": "serialization",
    "serialize_evaluation_result": "serialization",
    "ArtifactIntegrityError": "artifact_store",
    "ArtifactNotFoundError": "artifact_store",
    "ArtifactStoreError": "artifact_store",
    "ExperimentArtifactStore": "artifact_store",
    "StoredArtifact": "artifact_store",
    "CATALOG_SCHEMA_VERSION": "catalog",
    "CatalogArtifactRecord": "catalog",
    "CatalogComparisonRecord": "catalog",
    "CatalogIntegrityError": "catalog",
    "CatalogMetricRecord": "catalog",
    "CatalogNotFoundError": "catalog",
    "ExperimentCatalog": "catalog",
    "ExperimentCatalogError": "catalog",
}

__all__ = list(_MODULES)


def __getattr__(name):
    if name not in _MODULES:
        raise AttributeError(name)
    value = getattr(import_module("." + _MODULES[name], __name__), name)
    globals()[name] = value
    return value
