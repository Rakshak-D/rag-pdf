"""Embedding worker for the optional research providers. Run only with the research Python.

The product never imports PyTorch: this process does, through the research adapters
(``backend.embeddings``) with their default research configuration, and nothing else of the
research pipeline (no ChromaDB, no indexes, no run records). It reads one JSON request per line
on stdin and writes one JSON reply per line; it ends when stdin closes. Model files must already
be cached: downloads are disabled by the parent's environment.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]


class _Document:
    def __init__(self, content: str) -> None:
        self.page_content = content


class Worker:
    def __init__(self) -> None:
        self._text = None
        self._image = None
        self._config = None

    def config(self):
        if self._config is None:
            from backend.config.schema import ResolvedRunConfig

            self._config = ResolvedRunConfig()
        return self._config

    def text(self):
        if self._text is None:
            from backend.embeddings.text import TextEmbeddingAdapter

            self._text = TextEmbeddingAdapter(self.config())
        return self._text

    def image(self):
        if self._image is None:
            from backend.embeddings.image import ImageEmbeddingAdapter

            self._image = ImageEmbeddingAdapter(self.config())
        return self._image

    def embed_text(self, inputs: list[str]) -> list[list[float]]:
        # The product adds the model's task prefix before calling, as it does for Ollama models.
        return self.text().embed_documents([_Document(value or " .") for value in inputs]).embeddings.tolist()

    def embed_clip_text(self, inputs: list[str]) -> list[list[float]]:
        """OpenCLIP's own text encoder: the only encoder whose queries may meet its picture vectors."""
        import torch

        adapter = self.image()
        components = adapter.load()
        tokens = components.tokenizer(inputs).to(adapter.device)
        with torch.no_grad():
            vectors = components.model.encode_text(tokens)
            vectors = vectors / vectors.norm(dim=-1, keepdim=True)
        return vectors.float().cpu().tolist()

    def embed_images(self, images: list[str], temp_root: str) -> list[list[float]]:
        # The research adapter reads files: they exist only for this call, in the application's own temp folder.
        with tempfile.TemporaryDirectory(dir=temp_root, prefix="research-images-") as folder:
            objects = []
            for index, data in enumerate(images):
                path = Path(folder) / f"{index}.img"
                path.write_bytes(base64.b64decode(data))
                objects.append({"image_id": str(index), "path": str(path)})  # no caption: pure picture vectors
            batch = self.image().embed_images(objects)
            if batch.embeddings_created != len(images):
                raise ValueError("some pictures could not be read")
            return batch.embeddings.tolist()


def main() -> int:
    sys.path.insert(0, str(ROOT))
    out = sys.stdout
    worker = Worker()
    for line in sys.stdin:
        try:
            request = json.loads(line)
            # Libraries print progress to stdout; keep it away from the protocol.
            with contextlib.redirect_stdout(sys.stderr):
                if request["op"] == "text":
                    vectors = worker.embed_text(request["inputs"])
                elif request["op"] == "clip_text":
                    vectors = worker.embed_clip_text(request["inputs"])
                elif request["op"] == "images":
                    vectors = worker.embed_images(request["inputs"], request["temp"])
                else:
                    raise ValueError("unknown request")
            reply = {"ok": True, "embeddings": vectors}
        except MemoryError:
            reply = {"ok": False, "error": "insufficient_memory"}
        except Exception as exc:  # noqa: BLE001 - the parent shows a stable message
            memory = "out of memory" in str(exc).lower()
            print(f"research embedding failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            reply = {"ok": False, "error": "insufficient_memory" if memory else "model_error"}
        out.write(json.dumps(reply) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    raise SystemExit(main())
