import json

from starlette.applications import Starlette
from starlette.testclient import TestClient

from backend.product.api import build_routes
from backend.product.developer import developer_routes, issue, revoke
from .conftest import pdf_bytes


def test_engine_api_separation(harness):
    s = harness.app.app_state.services
    app = Starlette(routes=developer_routes(harness.config, s.db, s, build_routes(s)))
    token = issue(s.db, ["ingest", "documents", "evidence", "generate", "hybrid", "figures", "health", "models"])
    with TestClient(app, base_url="http://127.0.0.1:5173/api/v1/") as client:
        assert client.get("health").status_code == 401
        client.headers.update({"Authorization": "Bearer " + token, "X-RAG-PDF": "1"})
        assert client.get("health").is_success
        result = client.post("documents", content=pdf_bytes("The quartz sensor is cold."),
                             headers={"content-type": "application/pdf", "x-filename": "demo.pdf"})
        assert result.status_code == 201
        doc_id = result.json()["document"]["id"]
        doc = "documents/" + doc_id
        assert harness.wait_document(doc_id)["status"] == "ready"
        assert client.get(doc).json()["status"] == "ready"
        assert client.get(doc + "/pages/1/text").is_success
        assert client.get(doc + "/pages/1/regions").is_success
        assert client.get("models").json()["provider"] == "Ollama"
        assert client.post(doc + "/cancel").status_code == 403
        assert client.delete(doc).status_code == 403
        assert client.get("settings").status_code == 404
        assert client.post("generate", json={"documents": [], "query": "hi"}).status_code == 400
        body = {"documents": [doc_id], "query": "quartz"}
        assert client.post("hybrid", json=body).json()[0]["rects"]
        generated = client.post("generate", json=body)
        assert generated.is_success
        assert json.loads(generated.text.splitlines()[-1])["message"]["sources"][0]["page"] == 1
        with s.db.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0
        assert revoke(s.db, token.split(".")[0])
        assert client.get("models").status_code == 403
        client.headers["Authorization"] = "Bearer " + issue(s.db, ["delete"])
        assert client.delete(doc).status_code == 204
