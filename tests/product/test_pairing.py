from types import SimpleNamespace

from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from backend.product.pairing import ORIGIN, PairedEngine
from backend.product.security import BoundaryMiddleware


async def product(scope, receive, send):
    assert b"authorization" not in dict(scope["headers"])
    await JSONResponse({"ready": True})(scope, receive, send)


def test_browser_session_boundary():
    boundary = BoundaryMiddleware(product, allowed_hosts=frozenset({"127.0.0.1:5173"}), allowed_origins=frozenset())
    boundary.app_state = SimpleNamespace()
    engine = PairedEngine(boundary)
    engine.issue()
    client = TestClient(engine, base_url="http://127.0.0.1:5173")
    headers = {"Origin": ORIGIN, "X-RAG-PDF": "1", "Authorization": "Pair " + engine.code.decode()}
    preflight = {"Origin": ORIGIN, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "authorization,x-rag-pdf,content-type,x-filename"}
    path = "/api/pair"
    assert client.options(path, headers=preflight).status_code == 204
    assert client.options(path, headers={**preflight, "Origin": "https://preview.vercel.app"}).status_code == 403
    for invalid in [{"Host": "other.test"}, {"Origin": "null"}, {"Origin": ORIGIN + ".example.com"},
                    {"Authorization": "Pair invalid"}, {"X-RAG-PDF": "0"}]:
        assert client.post(path, headers={**headers, **invalid}).status_code in {401, 403}
    assert client.get("/api/documents").status_code == 403
    response = client.post(path, headers=headers)
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert client.post(path, headers=headers).status_code == 401
    headers["Authorization"] = "Bearer " + response.json()["token"]
    assert client.get("/api/status", headers=headers).json()["ready"]
    assert client.get("/api/status", headers=[*headers.items(), ("Origin", ORIGIN)]).status_code == 403
    for blocked in ["/api/v1/status", "/bootstrap-api/jobs", "/", "/api/%76%31/status"]:
        assert client.get(blocked, headers=headers).status_code == 403
    for private in ("/api/generation", "/api/generation/models"):
        assert client.put(private, headers=headers, json={"provider": "xAI"}).status_code == 403
        assert client.post(private, headers=headers, json={"provider": "xAI"}).status_code == 403
    assert client.delete(path, headers=headers).status_code == 204
    assert client.get("/api/status", headers=headers).status_code == 401
    headers["Authorization"] = "Pair " + engine.code.decode()
    engine.deadline = 0
    assert client.post(path, headers=headers).status_code == 401
    headers["Authorization"] = "Pair " + engine.code.decode()
    headers["Authorization"] = "Bearer " + client.post(path, headers=headers).json()["token"]
    assert client.get("/api/status", headers=headers).json()["ready"]
    assert client.put("/api/generation", headers=headers, json={}).status_code == 403
    engine.deadline = 0
    assert client.get("/api/status", headers=headers).status_code == 401


def test_paired_model_gate_checks_before_sending_input():
    import asyncio
    import httpx
    import pytest

    from backend.product.ollama import OllamaClient, OllamaError

    requests = []

    def show(request):
        requests.append(request.url.path)
        assert b"private" not in request.content
        return httpx.Response(200, json={"model_info": {"general.architecture": "test"}, "remote_host": "example.org"})

    client = OllamaClient("http://127.0.0.1:11434", transport=httpx.MockTransport(show), local_only=True)
    try:
        with pytest.raises(OllamaError):
            client.embed("alias", ["private"])
        stream = client.chat_stream("alias", [{"content": "private"}], options={}, keep_alive="1m", think=None)
        with pytest.raises(OllamaError):
            asyncio.run(anext(stream))
        assert requests == ["/api/show", "/api/show"]
    finally:
        client.close()
