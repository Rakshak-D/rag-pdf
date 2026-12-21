"""Run only with the integrated API enabled. The selected providers can charge for this request."""
from getpass import getpass
import json

import httpx


def main():
    headers = {"Authorization": "Bearer " + getpass("RAG-PDF token: "), "X-RAG-PDF": "1"}
    with httpx.Client(base_url="http://127.0.0.1:5173/api/v1/", headers=headers, trust_env=False,
                      follow_redirects=False, timeout=180) as client:
        for doc in client.get("documents").raise_for_status().json():
            print(doc["id"], doc["title"], doc["status"])
        body = {"documents": [input("Ready document ID: ").strip()], "query": input("Question: ").strip()}
        if input("Use configured inference and embedding providers? Charges may apply. Type yes: ") != "yes":
            return
        with client.stream("POST", "generate", json=body) as stream:
            stream.raise_for_status()
            for line in stream.iter_lines():
                event = json.loads(line)
                if event["type"] == "error":
                    raise SystemExit(event["code"])
                if event["type"] == "done":
                    answer = event["message"]
                    print(answer["status"], answer["content"])
                    for source in answer["sources"]:
                        if source["cited"]:
                            print(source["n"], source["document_id"], source["page"], source["rects"])
                    return
        raise SystemExit("Stream closed without a final answer")


if __name__ == "__main__":
    main()
