# Design direction

RAG-PDF keeps the *folio* identity: a warm desk, a raised white sheet, one highlighter colour used only for
evidence, Newsreader for reading and Instrument Sans for the interface. The work in this pass makes evidence
the signature interaction on every surface and makes technical answers first-class, on desktop, web and Android.

## Evidence is the signature

- **Citation flight (desktop and web).** Opening a citation sends its chip into the source panel and back on
  close, so the answer and its source stay one object. The ghost chip is a single positioned element animated
  with the Web Animations API; it is skipped under reduced motion and never blocks input.
- **Passage first.** The source panel opens at the cited passage, sized from the passage's own PDF coordinates,
  with a quiet lens dimming the rest of the page. *Passage / Page / Width* switch the framing and the choice is
  kept while moving between sources. Pictures still open whole and outlined. Highlight geometry is untouched.
- **Android.** Sources are numbered chips under the answer; the sheet shows the cited page with its highlight and
  leads into the reader. One ranked passage per attached document, and no sentence-level verification, remain true
  of the Android build and are not implied anywhere in the interface.

## Technical answers

Answers typeset inline and display math, matrices, highlighted code with copy, nested lists, tables and long URLs.

- Desktop: `mathParse.ts` is a TeX subset parser that builds plain data; `MathView.tsx` renders it as React
  elements. No `dangerouslySetInnerHTML`, no markup from model text. Unsupported commands are kept as their own
  source and flagged.
- Android: `Tex.java` is a port of the same parser. **`Typeset.java` lays the parsed tree out as boxes and draws it
  on a canvas** (fractions, roots, sub/superscripts, big operators with limits, accents, matrices and cases,
  `aligned` environments, delimiters that grow to their content, Greek and calligraphic/blackboard letters). It is
  not a WebView and takes no HTML. Display equations are a view in a horizontal scroller; tapping one opens it at
  28sp in a sheet with *Copy LaTeX* and *Copy as text*. Inline math becomes a `ReplacementSpan` only when its layout
  needs more than Unicode can say; otherwise it stays plain text. Formulas that are still streaming show their
  source until closed. This is a **TeX subset, not LaTeX**: what the parser does not know is shown as its source.
- Wide content never widens the page. Tables and display equations sit in a frame with *Copy* (TSV / original
  LaTeX) and *Expand* (a wide dialog on the web, a sheet on Android). Table columns keep a minimum width and the
  frame scrolls; the first column sticks, numeric columns right-align, and one unbroken identifier may break only
  when it is wider than its cell. The cause of the earlier mid-word headers was `overflow-wrap: anywhere`
  inherited from `.prose`, which collapses a cell's minimum content width to one character.
- While an answer streams, finished blocks keep their views and only the tail is rebuilt.
- Tests: web widths 320-1440 (`e2e/product/technical.spec.ts`) assert no horizontal page scroll, no broken ordinary
  words, readable headers, local table scroll, copy and expand; Android `Layout.problems` (instrumentation) asserts
  no cut words, clipped controls or small targets across a ten-configuration device matrix.

## Android conversation

- The opening state is the mark and what there is to resume: the document and page where reading stopped, recent
  documents (tap to attach) and earlier chats. A new user sees one action, *Add a PDF to ask about*; the composer
  works as a general chat. The provider setup lives only in the composer chip.
- Desktop home follows the same idea: a shelf of covers to answer from, then *Continue on page N* (kept on this
  device as a document id and page only), cards due, recent notes and, where the sidebar is hidden, recent chats.
- Questions are right-aligned bubbles. The `scope · provider · model` line appears only when it changes.
- The composer is one card: text, attachments, model, and a send/stop control that rests until there is text.
- History is grouped by day, searchable, previews the last question, pages in, and renames or deletes on long-press.
  On tablets it can sit beside the thread (open by default from 900dp, closable, remembered); the thread and composer
  stop widening at a reading measure.
- The document sheet leads with the list (chosen documents first). *Detach all* is a danger action in the heading of
  "In this chat"; *Apply* is the one primary footer action, with *Import PDF* and *Compare documents* beside it
  when they fit and stacked full width when they do not (`Widgets.Actions`). The cause of the earlier fragment
  ("Detach all" wrapping per character) was a WRAP-width button squeezed into the last slot of a horizontal row.
  The sheet measures its header and footer and gives the list the rest (`SheetColumn`), and below 120dp of list the
  footer scrolls with the content instead of pinning.
- Sheets rise with the app's easing, dim the page, and can be pulled down. Presses give a short scale response.
  Everything follows the system animator setting.

### Provider consent

Consent still precedes every transmission. It is now scoped to one **chat, provider and document set**: the first
send in that context asks, naming the documents; later sends in the same chat do not; attaching or detaching
documents, switching provider, or opening another chat asks again. Without documents the first send to a provider
still asks once. Nothing is sent when a question has no evidence. **Settings → Privacy → Remembered consent** lists
what is remembered per provider and forgets it; replacing or removing a provider's key forgets it as well, so a new
credential asks again. Cloud embeddings and image analysis are separate boundaries: each is its own provider slot
and is only active once configured. Desktop consent is the explicit provider setup in Settings (there is no per-send
dialog); that difference is deliberate and unchanged.

## Status bar and cutouts

The clipped clock seen in earlier handoff captures is produced by the emulator's simulated cutout overlay when it
is screenshotted; with the tall-cutout overlay enabled the app insets correctly and the clock is fully visible.

## Not changed

Palette tokens, generated Android resources, signing, licensing, release and deployment configuration, storage,
migrations, parser isolation and credential handling are as before.
