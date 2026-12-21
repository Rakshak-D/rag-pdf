"""Local-only profile transfers. Requests never supply filesystem paths or SQL."""
from __future__ import annotations

import os
import re
import tempfile
import uuid
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import backup

MAX_BYTES = 128 * 1024**2


def profiles(root: Path) -> list[str]:
    return ["Original"] + sorted(
        p.name for p in root.glob("Restore-*")
        if re.fullmatch(r"Restore-[0-9a-f]{12}", p.name)
        and p.resolve() == p.absolute() and (p / "State/rag-pdf.sqlite3").is_file()
    )


def transfer_routes(config, desktop_root: Path | None = None):
    root = desktop_root or config.state_dir.parent

    def transfer(action, data, digest):
        if action == "profiles":
            return JSONResponse(profiles(root) if desktop_root else [])
        if action == "select":
            name = data.decode("ascii")
            if not desktop_root or name not in profiles(root):
                raise ValueError
            with tempfile.TemporaryDirectory(dir=root) as folder:
                pending = Path(folder) / "profile"
                pending.write_text(name, encoding="ascii")
                os.replace(pending, root / "next-profile")
            return JSONResponse({"selected": name})
        with tempfile.TemporaryDirectory(dir=root) as folder:
            path = Path(folder) / "snapshot.zip"
            if action in ("export", "originals"):
                backup.create(config.database_path, path, config.library_dir if action == "originals" else None)
                if path.stat().st_size > MAX_BYTES:
                    return Response(status_code=413)
                return Response(path.read_bytes(), media_type="application/zip", headers={"Cache-Control": "no-store"})
            path.write_bytes(data)
            if action == "preview":
                return JSONResponse(backup.preview(path), headers={"Cache-Control": "no-store"})
            if action != "restore" or not digest:
                raise ValueError
            target = root / ("Restore-" + uuid.uuid4().hex[:12])
            backup.preview(path, target, digest)
            return JSONResponse({"profile": target.name, "location": str(target)})

    async def handle(request):
        if "authorization" in request.headers or request.headers.get("x-rag-pdf") != "1":
            return Response(status_code=403)
        data = bytearray()
        async for block in request.stream():
            if len(data) + len(block) > MAX_BYTES:
                return Response(status_code=413)
            data.extend(block)
        try:
            return await run_in_threadpool(transfer, request.path_params["action"], data,
                                           request.headers.get("x-backup-digest"))
        except Exception:
            # Do not reflect paths, database diagnostics or any uploaded data.
            return JSONResponse({"error": "Check archive, version and free disk space."}, status_code=400)

    return [Route("/api/backup/{action:str}", handle, methods=["POST"])]
