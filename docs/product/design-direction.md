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
- Android: `Tex.java` is a port of the same parser reading Unicode text; `Rich.java` draws blocks as text, spans
  and plain views; `Syntax.java` ports the highlighter. The two parsers share test vectors
  (`math.test.ts` and the instrumentation journey), and the Android journey asserts a technical answer renders.
- Wide content scrolls sideways inside its own block. While an answer streams, finished blocks keep their views and
  only the tail is rebuilt.

## Android conversation

- One calm opening state: the mark and recent documents (tap to attach). The provider setup lives only in the
  composer chip, so it is never repeated.
- Questions are right-aligned bubbles. The `scope · provider · model` line appears only when it changes.
- The composer is one card: text, attachments, model, and a send/stop control that rests until there is text.
- History is grouped by day, searchable, previews the last question, pages in, and renames or deletes on long-press.
  On tablets it stays beside the thread, and the thread and composer stop widening at a reading measure.
- The document sheet leads with the list (chosen documents first); Apply, Import PDF, Compare and Detach all sit in a
  sticky footer, and the "fresh context" note only appears when the selection changes.
- Sheets rise with the app's easing, dim the page, and can be pulled down. Presses give a short scale response.
  Everything follows the system animator setting.

### Provider consent

Consent still precedes every transmission. It is now scoped to one **chat, provider and document set**: the first
send in that context asks, naming the documents; later sends in the same chat do not; attaching or detaching
documents, switching provider, or opening another chat asks again. Without documents the first send to a provider
still asks once. Nothing is sent when a question has no evidence.

## Status bar and cutouts

The clipped clock seen in earlier handoff captures is produced by the emulator's simulated cutout overlay when it
is screenshotted; with the tall-cutout overlay enabled the app insets correctly and the clock is fully visible.

## Not changed

Palette tokens, generated Android resources, signing, licensing, release and deployment configuration, storage,
migrations, parser isolation and credential handling are as before.
