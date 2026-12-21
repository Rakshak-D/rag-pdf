# RAG-PDF V1 platform comparison

Desktop means the local browser experience and the packaged WebView2 client. The paired website has more restrictions. Android is a standalone native app. This inventory describes implementation at the December 2026 evaluation. A feature's presence does not imply hardware, live-provider or accessibility qualification.

| Capability | Desktop | Android | Assessment |
|---|---|---|---|
| General answers | Local or cloud with no index | Cloud with no PDF or embeddings | Equivalent for cloud |
| PDF chat | Attach one or more PDFs, follow up, detach | Attach existing files, import, change or clear scope | Functionally equivalent |
| Conversations | History, rename, delete, new conversation, drafts | History, rename, pin, unpin, clear, delete, drafts | Functionally equivalent |
| Search | Conversation history | History and current-thread search with previous and next results | Mobile results open in a sheet |
| Edit and retry | Edit recent prompt, retry and stop | Edit into a new conversation with prior completed turns from the current attachment epoch, retry, stop and interrupted history | Original thread stays intact. New attachment consent required |
| Sharing | Copy and Markdown export | Copy and system text sharing | Functionally equivalent for text |
| Sources | Citation popover, page panel, reader return | Per-answer sheets and native reader return | Functionally equivalent. Support checks are heuristic |
| Retrieval | Lexical, local and cloud vectors, hybrid, figures | SQLite FTS, optional MiniLM and cloud vectors, bounded evidence | Partial. Different ranking and figure support |
| Library | Import, covers, filter, index, multiple selection | Import, duplicate detection, filter by title, manage, index, sort by recent, name or page count, select for ZIP export or Compare | Partial. No bulk destructive actions |
| Reader | PDF.js, page entry, zoom, search, evidence and selections | Isolated PDFium on Android 14, platform renderer on newer versions, page search, zoom and reading position | Functionally equivalent for text PDFs. No general OCR |
| Reader extras | Figure detection, regions and saved outlines | Ask about a selected passage or cropped visible area and manage page bookmarks | Partial. No polygon editor or automatic figure scan on mobile |
| Notebook | Search, filters, saved answers, notes, passages and figures | Saved answers, passages, linked questions, editable notes, drafts, search, passage filter and selected or full text export with references | Partial. Desktop has more filters |
| Study | Editable decks, manual and generated cards, practice and due review | Local cloze and edited questions on saved passages, named decks, membership editor, grade history and cursor | Partial. No model-generated mobile decks. Due-order changes may change the resumed card |
| Scheduling | Per-card review dates | Again after ten minutes, known after one day then doubled intervals up to 90 days | Partial. Mobile uses a simple interval rule |
| Compare | Multi-document fact grid and references | Two passages or editable cited facts across up to six PDFs and five topics with export | Partial. Check conflicting values manually |
| Preferences | Reviewable memory controls and separate model settings | One opt-in editable preference field, disable and clear | Partial. No automatic mobile extraction or per-item manager |
| Providers | OpenAI, Anthropic, Gemini, Groq, xAI, OpenRouter, Ollama and approved compatible endpoints | Built-in cloud providers with protected profiles | Partial. No general custom endpoint or managed Ollama service on mobile |
| Offline | Reading, keyword retrieval, installed local encoders, study, Ollama if configured | Reading, keyword retrieval, installed MiniLM and local study | On-device answer generation deferred |
| Credential storage | Windows DPAPI or session storage on other desktop systems | Android Keystore | Platform-specific |
| Backup | Local Settings or offline CLI to a new profile. Windows profile switching. Optional UI encryption | Settings, document picker, optional encryption, preview and empty-library restore with page positions | Partial. No merge, cross-platform restore, key export or automatic replacement |
| Pairing and integration | Explicitly paired frontend, scoped local developer API | No remote service required | Platform-specific |

A saved answer can contain private source material. Share intentionally. Recheck measurements, units and qualifiers against the cited pages. Index matches alone cannot establish that an answer is correct.
