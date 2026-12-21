"""Opt-in quantized CPU text encoder. No network traffic during search or indexing."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import re
import threading
import unicodedata

import httpx
import numpy as np

from .ollama import ModelInfo, OllamaError

MINI = "onnx:all-MiniLM-L6-v2"
BGE = "onnx:bge-small-en-v1.5"
VOCAB = "07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3"
MODELS = {
    MINI: ("751bff37182d3f1213fa05d7196b954e230abad9",
           "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1", 22972370, 256),
    BGE: ("ea104dacec62c0de699686887e3f920caeb4f3e3",
          "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4", 34014426, 512),
}


def wordpieces(vocab, text, limit):
    normalized = unicodedata.normalize("NFD", text.lower())
    words = re.findall(r"[^\W_]+|[^\s\w]|_", "".join(c for c in normalized if unicodedata.category(c) != "Mn"))
    tokens = [101]
    for word in words:
        pieces = []
        start = 0
        while start < len(word):
            end = min(len(word), start + 100)
            while end > start:
                index = vocab.get(("##" if start else "") + word[start:end])
                if index is not None:
                    pieces.append(index)
                    break
                end -= 1
            if start == end:
                pieces = [100]
                break
            start = end
        tokens.extend(pieces)
        if len(tokens) >= limit - 1:
            break
    return tokens[:limit-1] + [102]


class Compact:
    def __init__(self, directory: Path, name: str):
        self.path = directory / name.split(":")[1]
        self.name = name
        self.lock = threading.Lock()
        self.session = None
        self.vocab = None

    def info(self):
        if not importlib.util.find_spec("onnxruntime") or not (self.path / "model.onnx").is_file():
            return None
        return ModelInfo(self.name, MODELS[self.name][2], "BERT", "Local CPU", "int8", ("embedding",),
                         MODELS[self.name][3], self.embedding_digest(self.name))

    def install(self):
        if not self.lock.acquire(blocking=False):
            raise OllamaError("busy", "The search model is busy.")
        try:
            self.path.mkdir(parents=True, exist_ok=True)
            revision, digest, size, _ = MODELS[self.name]
            base = f"https://huggingface.co/Xenova/{self.path.name}/resolve/{revision}/"
            with httpx.Client(timeout=45, trust_env=False) as client:
                for remote, name, expected, length in (("vocab.txt", "vocab.txt", VOCAB, 231508),
                                                     ("onnx/model_quantized.onnx", "model.onnx", digest, size)):
                    url = httpx.URL(base + remote)
                    for _ in range(6):
                        if url.scheme != "https" or not (url.host == "huggingface.co" or
                                                          url.host.endswith((".huggingface.co", ".hf.co"))):
                            raise ValueError()
                        with client.stream("GET", url) as response:
                            if response.is_redirect:
                                url = url.join(response.headers["location"])
                                continue
                            response.raise_for_status()
                            data = bytearray()
                            for chunk in response.iter_bytes(65536):
                                data.extend(chunk)
                                if len(data) > length:
                                    raise ValueError()
                            if hashlib.sha256(data).hexdigest() != expected:
                                raise ValueError()
                            temp = self.path / (name + ".partial")
                            temp.write_bytes(data)
                            temp.replace(self.path / name)
                            break
                    else:
                        raise ValueError()
        except (OSError, ValueError, httpx.HTTPError, KeyError):
            raise OllamaError("download_failed", "Could not download and verify the search model.") from None
        finally:
            self.lock.release()

    def embedding_digest(self, model):
        if model != self.name:
            raise OllamaError("embedding_model_unavailable")
        return hashlib.sha256(f"{MODELS[model]}:{VOCAB}:wp-nfd-v1:mean-mini-cls-bge:f32".encode()).hexdigest()

    def _load(self):
        import onnxruntime as ort
        if (self.path / "model.onnx").stat().st_size != MODELS[self.name][2] or (self.path / "vocab.txt").stat().st_size != 231508:
            raise ValueError("size")
        raw = (self.path / "model.onnx").read_bytes()
        vocab = (self.path / "vocab.txt").read_bytes()
        if hashlib.sha256(raw).hexdigest() != MODELS[self.name][1] or hashlib.sha256(vocab).hexdigest() != VOCAB:
            raise ValueError("checksum")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(raw, options, providers=["CPUExecutionProvider"])
        self.vocab = {token: i for i, token in enumerate(vocab.decode().splitlines())}

    def embed(self, model, inputs, *, keep_alive=""):
        self.embedding_digest(model)
        with self.lock:
            try:
                if self.session is None:
                    self._load()
                results = []
                for start in range(0, len(inputs), 4):
                    rows = [wordpieces(self.vocab, s, MODELS[model][3]) for s in inputs[start:start+4]]
                    ids = np.zeros((len(rows), max(map(len, rows))), dtype=np.int64)
                    for i, row in enumerate(rows):
                        ids[i, :len(row)] = row
                    mask = (ids != 0).astype(np.int64)
                    hidden = self.session.run(None, {"input_ids": ids, "attention_mask": mask,
                                                     "token_type_ids": np.zeros_like(ids)})[0]
                    for i, row in enumerate(rows):
                        vector = hidden[i, 0] if model == BGE else hidden[i, :len(row)].mean(axis=0)
                        results.append(vector.tolist())
                return results
            except Exception:
                raise OllamaError("compact_failed", "Check ONNX Runtime and reinstall the search model.") from None
