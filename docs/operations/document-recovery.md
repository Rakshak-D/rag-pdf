# Document workflow recovery

Uploading changes the source manifest. An older selection then becomes stale; it must not answer for the updated collection. Preview the current PDFs, choose **Use this index** for a compatible completed report, then **Ask documents**. Preview automatically reads report inventory. Selection is confirmed by ordinary-runtime readback. A fresh build always requires confirmation.

Running jobs resume polling when Documents is reopened. Completion refreshes preview and compatible reports. Refresh jobs reads the current bootstrap database; using a different bootstrap state directory does not import another directory's job history. Completed reports are discovered independently in the shared storage root.

If files exist without a completed compatible report, inspect the report checks and job details. Existing files remain preserved. Recovery of an incomplete fingerprint requires an operator-configured separate source/storage workspace; the UI does not delete or repair partial data. Advanced Index Builds remains available for custom configurations. Report compatibility is not a real-store or model-readiness claim.

## Historical prepared workspace

The manifest and build identifiers above describe a previous disposable workspace. Its files and saved selection were outside the canonical checkout and are not treated as current data. The old worktree, temporary directory, and environment paths are retired; do not use or recreate them. The historical report remains useful for understanding the source-change and stale-selection behavior, but it does not establish that the old index exists now.

For a current local launch, start from this checkout and use the project-local environment setup documented in [Local chat-first application](local-chat-first.md). The launcher defaults to `data/library`, `data/indexes`, and `.local-state` here. It does not import a historical index or saved selection. Inspect the current source manifest and compatible reports, then explicitly select a compatible completed index in Documents before asking a document question. Do not build or change an index as part of recovery unless that operation is separately planned and resource-approved.

The prior two-PDF selection was read back through the local gateway in a separate ordinary state directory. That historical result does not establish the current index or selection. Startup does not load model weights. Ollama must be configured separately; General Chat uses browser preferences and Document Chat preserves the selected RunPlan. Wait for each operation to finish before another model operation.

This correction verified browser upload, changed-source preview invalidation, compatible report selection/readback, composer recovery, Settings persistence, and empty Results. No new real inference or index build was run. Previous Gemma inference nearly exhausted physical RAM; recheck resources before attempting it. Full multimodal retrieval and benchmark evaluation remain unverified. The original text-only demonstration record is in docs/DEMO.md.

The conversation sprint automatically checks preparation when Documents opens. Use Check documents for a manual refresh. New Chat keeps earlier chats in the conversation picker; navigation and reload preserve tab-session transcripts and drafts. See local-chat-first.md for storage and evidence-expiry behavior.

## Avoid an older running frontend

A browser refresh cannot change the checkout that a running Vite process serves.
The launcher prints `Source checkout:`. Confirm it names the canonical project directory. Historical reports recorded older external worktrees and a frontend on port 5173; those locations are not part of the current setup. Do not terminate an unknown listener. Choose an unused supported port offset or stop only an app you own from its original terminal. Occupied ports now fail before any service starts.
