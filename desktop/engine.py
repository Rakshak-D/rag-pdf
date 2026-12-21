"""Start only from the native host. Parent EOF initiates graceful shutdown."""
import asyncio
import os
from pathlib import Path
import secrets
import socket
import sys

import uvicorn
from starlette.responses import Response

from backend.product.config import AppConfig
from backend.product.server import create_app


async def main():
    root = Path(os.environ["LOCALAPPDATA"]) / "RAG-PDF"
    from backend.product.transfer import profiles

    desktop_root = root
    profile = os.environ.get("RAG_PROFILE", "Original")
    if profile not in profiles(root):
        raise ValueError("Invalid profile")
    if profile != "Original":
        root = root / profile
    token = secrets.token_urlsafe(32)
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 5197))
        config = AppConfig.from_environment({}, port=5197, state_dir=root / "State",
                                            library_dir=root / "Library", temp_dir=root / "Temp")
        app = create_app(config, desktop_root=desktop_root)

        async def authenticated(scope, receive, send):
            if scope["type"] == "http":
                supplied = [v for k, v in scope["headers"] if k.lower() == b"x-rag-desktop"]
                if len(supplied) != 1 or not secrets.compare_digest(supplied[0], token.encode()):
                    await Response(status_code=403)(scope, receive, send)
                    return
            await app(scope, receive, send)

        class Server(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                if self.started:
                    print(token, flush=True)

        server = Server(uvicorn.Config(authenticated, access_log=False, log_level="warning", ws="none"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        # Framework StreamWriter can emit a UTF-8 preamble on the redirected
        # pipe. Only EOF means that the parent closed the window or exited.
        def wait_for_parent():
            while sys.stdin.buffer.read1(4096):
                pass

        await asyncio.to_thread(wait_for_parent)
        services = app.app_state.services
        services.chat.request_shutdown()
        services.studio.jobs.request_shutdown()
        server.should_exit = True
        await task


if __name__ == "__main__":
    asyncio.run(main())
