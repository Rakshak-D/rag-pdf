$RagPdfProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$RagPdfState = Join-Path $RagPdfProjectRoot '.local-state'
$RagPdfCache = Join-Path $RagPdfProjectRoot '.local-cache'
$RagPdfTemp = Join-Path $RagPdfProjectRoot '.local-temp'
$RagPdfSource = Join-Path $RagPdfProjectRoot 'data\research-library'
$RagPdfIndexes = Join-Path $RagPdfProjectRoot 'data\indexes'
$RagPdfFrontend = Join-Path $RagPdfProjectRoot 'frontend'

foreach ($RagPdfDirectory in @(
    $RagPdfState,
    (Join-Path $RagPdfState 'artifacts'),
    (Join-Path $RagPdfState 'bootstrap'),
    $RagPdfCache,
    $RagPdfTemp,
    $RagPdfSource,
    $RagPdfIndexes,
    (Join-Path $RagPdfFrontend 'test-results'),
    (Join-Path $RagPdfProjectRoot 'logs')
)) {
    New-Item -ItemType Directory -Path $RagPdfDirectory -Force | Out-Null
}

$RagPdfHuggingFace = Join-Path $RagPdfCache 'huggingface'
$env:RAG_WORKBENCH_LOCAL_STATE_DIR = $RagPdfState
$env:RAG_WORKBENCH_DATA_DIR = $RagPdfSource
$env:RAG_WORKBENCH_INDEX_STORAGE_ROOT = $RagPdfIndexes
$env:RAG_WORKBENCH_BOOTSTRAP_PDF_SOURCE_DIR = $RagPdfSource
$env:RAG_WORKBENCH_BOOTSTRAP_INDEX_STORAGE_ROOT = $RagPdfIndexes
$env:RAG_WORKBENCH_BOOTSTRAP_STATE_DIR = Join-Path $RagPdfState 'bootstrap'
$env:RAG_WORKBENCH_ARTIFACT_STORE_DIR = Join-Path $RagPdfState 'artifacts'
$env:RAG_WORKBENCH_CATALOG_DB_PATH = Join-Path $RagPdfState 'catalog.sqlite3'
$env:RAG_WORKBENCH_JOBS_DB_PATH = Join-Path $RagPdfState 'jobs.sqlite3'
Remove-Item Env:RAG_WORKBENCH_BUILD_REPORT_PATH -ErrorAction SilentlyContinue

$env:TEMP = $RagPdfTemp
$env:TMP = $RagPdfTemp
$env:TMPDIR = $RagPdfTemp
$env:PYTHONPYCACHEPREFIX = Join-Path $RagPdfCache 'pycache'
$env:PIP_CACHE_DIR = Join-Path $RagPdfCache 'pip'
$env:npm_config_cache = Join-Path $RagPdfCache 'npm'
$env:TIKTOKEN_CACHE_DIR = Join-Path $RagPdfCache 'tiktoken'
$env:HF_HOME = $RagPdfHuggingFace
$env:HF_HUB_CACHE = Join-Path $RagPdfHuggingFace 'hub'
$env:HF_ASSETS_CACHE = Join-Path $RagPdfHuggingFace 'assets'
$env:HF_DATASETS_CACHE = Join-Path $RagPdfHuggingFace 'datasets'
$env:TRANSFORMERS_CACHE = Join-Path $RagPdfHuggingFace 'hub'
$env:SENTENCE_TRANSFORMERS_HOME = Join-Path $RagPdfCache 'sentence-transformers'
$env:TORCH_HOME = Join-Path $RagPdfCache 'torch'
$env:XDG_CACHE_HOME = Join-Path $RagPdfCache 'xdg'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $RagPdfFrontend '.playwright'
$env:HF_HUB_DISABLE_TELEMETRY = '1'
