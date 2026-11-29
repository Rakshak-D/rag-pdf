# Local chat-first application

## Start the app

From the canonical checkout, initialize its project-local paths and launch the
application:

```powershell
. .\scripts\project-env.ps1
python scripts/start_local_app.py
```

The launcher requires Node.js and the frontend's locked npm dependencies. It
starts the ordinary API, bootstrap API, credential-holding gateway, and Vite
only on `127.0.0.1`; the UI is at `http://127.0.0.1:5173`. The launcher uses
`data/library`, `data/indexes`, and `.local-state` inside this checkout by
default, and does not load
embedding or reranking models. Stop the services with Ctrl+C. The launcher
stops only child processes it created. On Windows, Ctrl+C is sent as a console
break to those owned services and shutdown is bounded; the launcher never
stops Ollama or unrelated processes. On Linux and macOS, a SIGTERM sent to the
launcher also stops its owned services and allows the bootstrap process to
release its ownership marker during an idle shutdown. A hard kill cannot
guarantee cleanup.

The project environment script also directs application databases, artifacts,
temporary files, Python and npm caches, Hugging Face/Sentence Transformers and
Torch caches, and Playwright browser files into ignored project-local folders.
Python environments belong in `.venv`; create and activate one from the
checkout before installing pinned requirements. Browser traces and reports are
kept under `frontend/test-results`. The script clears a legacy report override
so an old index is never selected on startup. The existing research database
under `data/database` is preserved and is not selected as the product index.

The launcher still accepts explicit path overrides for isolated tests. For
ordinary local use, source, index, runtime state, and cache directories should
remain under this checkout. Existing shared Ollama model storage is not moved
or modified by the project environment script.

## Local access boundary

The launcher generates distinct random ordinary and bootstrap bearer tokens for
each run. The ordinary API receives only its token, the bootstrap API receives
only its token, and the loopback gateway receives both to inject the appropriate
credential for a fixed allowlist of same-origin API routes. The browser and Vite
receive neither token. Existing authenticated API clients retain bearer-token
mode for tests and independent development. The backend APIs remain
authenticated.

The gateway accepts one configured loopback `Host` and same-origin browser
requests, requires an exact `Origin` on state-changing methods, rejects unsafe
paths and unlisted routes, and uses fixed loopback upstreams. It bounds request
and response bodies and permits only JSON and the supported image content
types. Do not expose the gateway or Vite on a network interface. Loopback and
separate service credentials protect the local application from ordinary
cross-origin browser access; they are not a security boundary against other
processes running as the same operating-system user, who may be able to inspect
or control that user's processes.

The application's embedded Chroma client disables Chroma product telemetry.
Model packages may still need to download weights if they are not cached.

## Chat modes and model behavior

General Chat calls the configured local Ollama service through the ordinary
authenticated API. It does not inspect documents, open Chroma, load embedding
models, or attach citations. The default model comes from the existing configured
RunConfig (`llm_model`) and may be overridden for a General Chat request only by
a model reported as installed by the local Ollama API. The Settings page lists
that verified catalog; a selected model applies to the current browser session
and the next request. The configured model is not rewritten, and research
RunPlans are unaffected. Settings sends validated temperature and output-token limits with General Chat requests;
there is no unsupported universal “thinking” switch.

General Chat permits one active generation per ordinary runtime. Ollama owns
its model memory in a separate process. RAG-PDF does not claim that closing a
browser request cancels inference inside Ollama. Start and configure Ollama
separately; no model is downloaded automatically. A missing/unreachable model
is reported as an unavailable service/model, not replaced with another model.

The authenticated ordinary API exposes `GET /api/v1/chat/models`, returning an
availability state, the configured model, whether it is installed, and a
bounded list of installed model names. `POST /api/v1/chat` accepts a strict JSON
object with `question` (1–4,000 characters), optional `history` (up to eight
complete user/assistant turns and 32,000 combined characters), and an optional
installed `model` name. The response contains a general-mode answer and the
model used; it contains no document citations. Requests and responses are
bounded by the ordinary runtime's configured body limit, and responses use
`Cache-Control: no-store`. Stable failures include `ollama_unavailable`,
`chat_model_unavailable`, `ollama_capacity_unavailable`,
`chat_capacity_exhausted`, and `chat_generation_timeout`. The last code reflects
the local HTTP client's timeout result; it does not prove Ollama stopped an
inference already accepted by its server. RAG-PDF does not currently offer a
separate hard server-side generation deadline or inference-cancellation
guarantee.

Document Chat reuses the existing Ask API and requires an explicitly selected
index. It reports actual returned passages, citations, source pages, and
authenticated image evidence. Index selection itself does not prove Chroma or
model readiness. General Chat remains available without documents or an index.

Conversations are owned by App rather than a route. Navigating to Settings,
Documents, or Results preserves the active transcript and draft. Pending replies
continue in their original conversation while another page is open. Conversation
switching, deletion and New Chat are disabled during generation. Navigation does
not promise model cancellation; reload or disconnect may interrupt the browser
request while Ollama continues working.

The conversation picker supports up to ten conversations. General and Document
conversations have separate drafts and histories. General Chat sends at most
eight complete prior turns and 32,000 history characters. Document questions
remain independent; each answer retains its own index and source identities.
New Chat creates another conversation without deleting the previous one. Delete
conversation requires confirmation. At 100 messages, start another conversation.

A versioned, validated sessionStorage record is limited to 256 KiB. It saves
transcripts, drafts, General Chat history and document identity hashes for this
browser tab session. It contains no API credentials, retrieved passages, image
references or blobs. Treat saved chat text as private local browser data.
Reload restores the transcript, but document citation links and image evidence
are intentionally not restored: the UI marks that evidence as expired. Ask again
for fresh evidence. Invalid records recover with a notice. Storage failure keeps
the current conversation in memory and warns that reload cannot be relied on.
Closing a browser tab normally ends its session; browser session restoration may
retain sessionStorage. There is no server-side or cross-device chat history.

Documents automatically checks the complete configured PDF collection and
compatible reports. Preparation is read-only. New builds remain explicitly
confirmed and fresh-only. Leaving the page preserves preview and job context;
returning refreshes source inventory and compatibility. Uploading a PDF changes
the collection identity and invalidates the prior readiness state. Previous-index
checks and job history remain available in secondary disclosures.

## Existing workflows

The primary navigation is Chat, Library and Settings. PDFs can also be attached
from the Chat composer, but they are added to the same shared collection and
still require explicit preparation in Library. Settings links to **Advanced
Research**, which provides access to persisted Results, evaluations, ablations,
jobs and index-build details. Existing `/documents`, `/artifacts`,
`/index-builds`, `/jobs`, `/experiments/*`, artifact-detail, `/overview`, and
legacy `/ask` routes remain available for bookmarks and direct navigation.

For the verified local text-RAG example and its resource limits, see
[`docs/DEMO.md`](../DEMO.md).

## Conversation navigation

General Chat and Chat with PDFs keep distinct conversations and drafts. Mode
switching returns to the last conversation selected in that mode, including an
older chat chosen from the picker. An internal switch writes a non-secret
conversation ID and mode to the URL; no message text or credential is placed
there. An explicit valid conversation ID is authoritative. A mode-only URL
chooses the remembered conversation of that mode. Plain `/` preserves the
active conversation. Back/Forward restores the conversation in its history
entry. Picker choices, new chats, and mode buttons use this same policy. A link to a deleted or unknown conversation falls back to the active chat without creating a replacement.

Navigation intent is remembered without changing the displayed conversation
before the router commits. URL reconciliation and bounded session persistence
complete before paint, avoiding rapid Back/Forward and reload races. Older
version-1 session records without per-mode memory remain supported. Model
discovery must finish before General Chat can send, so an early request does
not silently omit the saved model preference.

For parallel checkout verification use `python scripts/start_local_app.py
--port-offset 100` (on one command line). All four loopback ports move together;
the gateway's exact Host and Origin protections move with them. The accepted
offset range is 0..10000. The launcher reports its source checkout and rejects
occupied ports before starting children. This does not qualify Windows strict
listener enumeration; it is a local startup collision check.

Vite keeps optimizer state in each frontend checkout under `.vite-cache`, so parallel worktrees can reuse installed dependencies without sharing their generated optimizer cache. This directory is ignored by Git. Existing dependency caches are not deleted.
