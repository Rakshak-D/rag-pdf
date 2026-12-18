from starlette.testclient import TestClient

from backend.product.developer import create_developer_app, issue, revoke
from .conftest import pdf_bytes


def test_separate_listener_scopes_and_revocation(harness):
    db = harness.app.app_state.services.db
    doc = harness.upload(pdf_bytes("The quartz sensor is cold."))
    harness.wait_document(doc["id"])
    with TestClient(create_developer_app(harness.config, db), base_url="http://127.0.0.1:5173") as client:
        assert client.get("/api/v1/documents").status_code == 401
        token = issue(db, ["documents"])
        client.headers.update({"Authorization": "Bearer " + token, "X-RAG-PDF": "1"})
        assert client.get("/api/v1/documents").json()[0]["id"] == doc["id"]
        assert client.get("/api/status").status_code == 404
        body = {"documents": [doc["id"]], "query": "quartz"}
        assert client.post("/api/v1/evidence", json=body).status_code == 403
        assert revoke(db, token.split(".")[0])
        assert client.get("/api/v1/documents").status_code == 403
        client.headers["Authorization"] = "Bearer " + issue(db, ["evidence"])
        hit = client.post("/api/v1/evidence", json=body).json()[0]
        assert hit["page"] == 1 and hit["rects"]
        assert client.post("/api/v1/evidence", json={**body, "limit": 0}).status_code == 400
