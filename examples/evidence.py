"""Read one page reference. Requires a local token with documents and evidence scopes."""
from getpass import getpass

import httpx


def main():
    headers = {"Authorization": "Bearer " + getpass("RAG-PDF token: "), "X-RAG-PDF": "1"}
    with httpx.Client(base_url="http://127.0.0.1:5198/api/v1/", headers=headers, trust_env=False,
                      follow_redirects=False, timeout=20) as client:
        docs = client.get("documents").raise_for_status().json()
        for doc in docs:
            print(doc["id"], doc["title"], doc["status"])
        query = {"documents": [input("Document ID: ").strip()], "query": input("Search: ").strip(), "limit": 1}
        for hit in client.post("evidence", json=query).raise_for_status().json():
            print("Page", hit["page"], hit["rects"], hit["text"])


if __name__ == "__main__":
    main()
