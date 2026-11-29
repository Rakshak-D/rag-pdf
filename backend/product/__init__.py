"""RAG-PDF product application: one local server for documents and conversations.

This package is independent of the research pipeline in ``backend.engine`` and
``backend.experiments``. It does not import Torch, Chroma, or model weights;
embeddings and generation run through the local Ollama service.
"""

import os as _os

# NumPy's OpenBLAS reserves buffers for every logical CPU at import (about 360 MB
# of committed memory on a 12-thread laptop). Retrieval only multiplies small
# matrices, so two threads are plenty; this keeps the server near 90 MB.
_os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")

__version__ = "1.0.0"
