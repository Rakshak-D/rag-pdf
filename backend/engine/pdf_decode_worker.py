"""Decode a staged PDF snapshot in a task-owned process."""

from dataclasses import asdict
import json
import sys

from backend.config.schema import ResolvedRunConfig
from backend.engine.ingestion import _extract_pdf_pages


def main() -> None:
    payload = sys.stdin.buffer.read(1024 * 1024 + 1)
    if len(payload) > 1024 * 1024:
        raise ValueError("decoder request exceeds its size limit")
    request = json.loads(payload)
    result = _extract_pdf_pages(
        ResolvedRunConfig.model_validate(request["config"]),
        request["snapshot_root"],
        request["storage_root"],
        request["manifest_hash"],
        request["image_output_root"],
    )
    json.dump(asdict(result), sys.stdout, ensure_ascii=True)


if __name__ == "__main__":
    main()
