import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import type { Asked, Message, Notice, Quote, Source } from "../api/types";
import { EvidenceList, FigureCrop } from "../collect/Evidence";
import { itemsOf } from "../collect/store";
import { messageForCode } from "../format";
import { Icon } from "../ui/Icon";
import { Mark } from "../ui/Logo";
import { AnswerFigures } from "./AnswerFigures";
import { rememberOrigin } from "./flight";
import { Markdown, placeAfter } from "./Markdown";

/** The model's own reasoning, apart from the answer and closed unless opened. Shown only when the
 *  model really sent some; the running clock is the time since its first reasoning arrived. */
function Reasoning({ text, milliseconds, since, running }: { text: string; milliseconds: number | null; since: number | null; running: boolean }) {
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [running]);
  const seconds = Math.max(1, Math.round((running && since ? now - since : milliseconds ?? 0) / 1000));
  return (
    <div className={`reasoning${running ? " reasoning--running" : ""}`}>
      <button type="button" className="reasoning__toggle" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        <Icon name="bulb" size={14} />
        <span>{running ? `Thinking · ${seconds}s` : milliseconds === null ? "Thinking" : `Thought for ${seconds}s`}</span>
        <Icon name="down" size={12} />
      </button>
      {open ? <div className="reasoning__text" tabIndex={0}>{text}</div> : null}
    </div>
  );
}

export interface AnswerView {
  checking?: string;
  activity?: string;
  thinking?: string;
  thinkingMs?: number | null;
  thinkingSince?: number | null;
  id: string;
  content: string;
  mode: "general" | "documents" | null;
  model: string | null;
  sources: Source[];
  notices: Notice[];
  status: Message["status"] | "thinking" | "writing";
  errorCode: string | null;
  errorMessage: string | null;
}

export function answerFromMessage(message: Message): AnswerView {
  const errorNotice = message.notices.find((notice) => notice.code === "error");
  return {
    id: message.id,
    content: message.content,
    mode: message.mode,
    model: message.model,
    sources: message.sources,
    notices: message.notices.filter((notice) => notice.code !== "error"),
    status: message.status,
    thinking: message.thinking ?? "",
    thinkingMs: message.thinking_ms ?? null,
    errorCode: message.error_code,
    errorMessage: errorNotice?.message ?? null,
  };
}

function noticeText(notice: Notice): string | null {
  const title = notice.document_title ? `“${notice.document_title}”` : "A document";
  switch (notice.code) {
    case "document_processing": return `${title} was not searched because it is still being prepared.`;
    case "document_no_text": return `${title} has no searchable text, so it was not searched.`;
    case "document_unavailable": return `${title} could not be read, so it was not searched.`;
    case "no_citations": return "This answer cites none of the passages. Check the sources before relying on it.";
    case "answer_truncated": return "The answer reached the length limit and may be incomplete.";
    case "mixed_citation_review": return "Check each citation against its passage or picture. The model can misattribute mixed sources.";
    case "not_covered": return null;
    case "no_figures_found": return "No pictures were found on the pages of the attached documents.";
    case "no_matching_figure": return "No picture in the attached documents matches what you asked to see.";
    case "figures_index_pending": return "Picture search is still being prepared. Try again when indexing finishes.";
    case "figures_not_examined": return `The pictures are shown but were not examined. ${notice.message ?? "No model that reads images is available."}`;
    case "figure_not_read": return `The picture on page ${notice.count} could not be examined.`;
    case "figures_partial_scan": return `Pictures were looked for in the first ${notice.count} pages of ${title}.`;
    default: return null;
  }
}

interface AnswerProps {
  answer: AnswerView;
  onOpenSource: (source: Source) => void;
  activeSource: number | null;
  onRetry?: (() => void) | undefined;
  onStop?: (() => void) | undefined;
  onSave?: (() => Promise<boolean>) | undefined;
}

function MoreFigures({ items, render }: { items: Source[]; render: (items: Source[]) => ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="answer-figures-more">
      <button type="button" className="link-button" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        <Icon name="down" size={12} />{open ? "Fewer figures" : `${items.length} more ${items.length === 1 ? "figure" : "figures"} found`}
      </button>
      {open ? render(items) : null}
    </div>
  );
}

export function AssistantMessage({ answer, onOpenSource, activeSource, onRetry, onStop, onSave }: AnswerProps) {
  const [showAll, setShowAll] = useState(false);
  const [copied, setCopied] = useState(false);
  const [saved, setSaved] = useState(false);
  // Related pictures were never given to the model: they are not among what it read or searched.
  const read = answer.sources.filter((source) => !source.supporting || source.cited);
  const cited = read.filter((source) => source.cited);
  const others = read.filter((source) => !source.cited);
  // Pictures the reader selected are always listed, whether or not the answer wrote their citations.
  // Pictures found for the question are shown in the answer itself.
  const figures = answer.sources.filter((source) => source.kind === "figure" && !source.auto);
  const found = answer.sources.filter((source) => source.kind === "figure" && source.auto);
  const figure = figures[0];
  const selectedExamined = figures.filter((source) => source.viewed).length;
  const unciteds = figures.filter((source) => !source.cited);
  const examined = found.filter((source) => source.viewed).length;
  const visibleSources = cited.length ? (showAll ? [...cited, ...others] : [...unciteds, ...cited].sort((a, b) => a.n - b.n))
    : (showAll ? read : figures);
  const memory = answer.notices.find((notice) => notice.code === "memory_included");
  const modelName = answer.model?.replace(/:latest$/, "") ?? "";
  // Where the answer came from and which model wrote it: kept quiet, beside the answer's actions.
  const recap = answer.notices.some((notice) => notice.code === "conversation_recap");
  const usage = answer.notices.find((notice) => notice.code === "token_usage")?.message;
  const origin = [recap ? "Conversation recap" : answer.mode === "documents" ? "From your documents"
    : answer.mode === "general" ? "General answer, not from your documents" : "",
    modelName ? `answered by ${modelName}` : "", usage].filter(Boolean).join(" · ");
  const live = answer.status === "thinking" || answer.status === "writing";
  const notices = answer.notices.filter((notice) => notice.code !== "figures_index_pending" || answer.model)
    .map(noticeText).filter((text): text is string => text !== null);
  // Documents behind the cited passages (or, without citations, the documents searched).
  const documentCount = new Set((cited.length ? cited : read).map((source) => source.document_id)).size;
  const sourceByNumber = new Map(answer.sources.map((source) => [source.n, source]));

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(answer.content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  const preview = (n: number) => {
    const source = sourceByNumber.get(n);
    return source ? { title: source.document_title, page: source.page, text: source.text } : null;
  };
  // While the answer is being written a picture appears once its paragraph cites it; the rest follow at the end.
  // A related picture sits after the first paragraph citing a passage from its own page.
  const anchors: Record<number, number[]> = {};
  for (const picture of found) {
    if (!picture.supporting) continue;
    anchors[picture.n] = read.filter((source) => source.kind !== "figure" && source.document_id === picture.document_id
      && source.page === picture.page).map((source) => source.n);
  }
  const inline = placeAfter(answer.content, found.map((source) => source.n), anchors).flat();
  const unplaced = live ? [] : found.filter((source) => !inline.includes(source.n) && !source.extra);
  const extra = live ? [] : found.filter((source) => !inline.includes(source.n) && source.extra);
  const gallery = (items: Source[]) => <AnswerFigures items={items} onOpen={onOpenSource} active={activeSource} />;
  const documentsRead = new Set(answer.sources.map((source) => source.document_id)).size;
  const oneDocument = documentsRead === 1 && answer.sources.length > 1;

  return (
    <article className={`message message--assistant${live ? " message--live" : ""}`} aria-busy={live}>
      {figure || answer.mode === "documents" ? (
        <div className="message__meta">
          {figure ? (
            <span className="grounding grounding--documents"><Icon name="crop" size={13} />
              {selectedExamined > 1 ? `Looked at ${selectedExamined} figures`
                : selectedExamined ? "Looked at a figure" : figures.length > 1 ? "Selected figures" : "Selected figure"}</span>
          ) : <span className="grounding grounding--documents"><Icon name="file" size={13} />From your documents
            {examined ? ` · ${examined} ${examined === 1 ? "picture" : "pictures"} examined` : ""}</span>}
        </div>
      ) : null}

      {answer.thinking ? <Reasoning text={answer.thinking} milliseconds={answer.thinkingMs ?? null} since={answer.thinkingSince ?? null}
        running={live && !answer.content} /> : null}

      {!answer.content && live && !answer.thinking ? (
        <div className="thinking" role="status">
          {answer.mode === "documents" && answer.sources.length && !answer.activity ? (
            <>
              <p className="thinking__label"><span className="reading-lines" aria-hidden="true"><i /><i /><i /></span>
                {figure ? "Looking at the figure" : <>Reading {answer.sources.length} {answer.sources.length === 1 ? "passage" : "passages"}{documentsRead > 1 ? ` from ${documentsRead} documents` : ""}</>}</p>
              <ol className="thinking__passages" aria-hidden="true">
                {answer.sources.slice(0, 8).map((source, index) => (
                  <li key={source.n} style={{ animationDelay: `${index * 70}ms` }}>
                    <span className="thinking__n">{source.n}</span>{documentsRead > 1 ? `${source.document_title.split(" ").slice(0, 2).join(" ")} · ` : ""}p. {source.page}
                  </li>
                ))}
              </ol>
            </>
          ) : (
            <p className="thinking__label"><Mark size={18} busy />{answer.checking ? `Testing that ${answer.checking.replace(/:latest$/, "")} can read images`
              : answer.activity ? answer.activity : answer.mode === "documents" ? "Searching your documents" : "Waiting for the model"}</p>
          )}
        </div>
      ) : null}

      {answer.content ? (
        <Markdown
          text={answer.content}
          sourceCount={answer.sources.length}
          onCitation={(n) => { const source = sourceByNumber.get(n); if (source) onOpenSource(source); }}
          citedLabel={(n) => { const source = sourceByNumber.get(n); return source ? `Source ${n}: ${source.document_title}, page ${source.page}` : `Source ${n}`; }}
          preview={preview}
          {...(found.length ? { attach: { numbers: found.map((source) => source.n), anchors,
            render: (numbers: number[]) => gallery(found.filter((source) => numbers.includes(source.n))) } } : {})}
        />
      ) : null}
      {unplaced.length ? gallery(unplaced) : null}
      {extra.length ? <MoreFigures items={extra} render={gallery} /> : null}
      {answer.status === "writing" ? <span className="caret" aria-hidden="true" /> : null}

      {answer.status === "failed" ? (
        <div className="message__error" role="alert">
          <Icon name="alert" size={16} />
          <span>{answer.errorMessage ?? messageForCode(answer.errorCode)}</span>
          {onRetry ? <button type="button" className="button button--small" onClick={onRetry}>Try again</button> : null}
        </div>
      ) : null}
      {answer.status === "stopped" ? <p className="message__note">{answer.content ? "Stopped before the end." : "Stopped."}</p> : null}
      {notices.length ? (
        <ul className="message__notices">{notices.map((text) => <li key={text}><Icon name="alert" size={14} />{text}</li>)}</ul>
      ) : null}

      {read.length && !live ? (
        <div className="sources">
          <span className="sources__label">{cited.length ? `${cited.length} cited` : figure ? "Shown to the model" : "Searched"}
            {documentCount > 1 ? ` · ${documentCount} documents` : ""}</span>
          <ol className="sources__chips">
            {visibleSources.map((source) => (
              <li key={source.n}>
                <button type="button" className={`source-chip${source.cited ? " source-chip--cited" : ""}${activeSource === source.n ? " source-chip--active" : ""}`}
                  data-n={source.n} onClick={(event) => { rememberOrigin(event.currentTarget.querySelector(".source-chip__n") ?? event.currentTarget, source.n); onOpenSource(source); }} aria-label={`Open source ${source.n}: ${source.document_title}, page ${source.page}`}>
                  <span className="source-chip__n">{source.n}</span>
                  {oneDocument ? <span className="source-chip__title">{source.kind === "figure" ? "Figure" : ""}</span>
                    : <span className="source-chip__title">{source.kind === "figure" ? "Figure · " : ""}{source.document_title}</span>}
                  <span className="source-chip__page">p. {source.page}</span>
                </button>
              </li>
            ))}
          </ol>
          {(figure ? read.length > visibleSources.length || showAll : cited.length ? others.length > 0 : true) ? (
            <button type="button" className="link-button sources__more" aria-expanded={showAll} onClick={() => setShowAll((value) => !value)}>
              {showAll ? "Fewer" : figure ? "+ page text" : cited.length ? `+${others.length} searched` : `Show ${read.length} passages`}
            </button>
          ) : null}
        </div>
      ) : null}

      <div className="message__actions">
        {!live && origin ? (
          <span className="message__origin" tabIndex={0} role="img" aria-label={origin} data-tip={origin}>
            <Icon name={answer.mode === "documents" ? "file" : "chat"} size={14} />
          </span>
        ) : null}
        {!live && memory ? (
          <span className="message__memory" tabIndex={0} data-tip={`${memory.count ?? 1} saved ${memory.count === 1 ? "memory was" : "memories were"} given to the model (Settings)`}>
            Memory</span>
        ) : null}
        {live && onStop ? (
          <button type="button" className="button button--small button--ghost" onClick={onStop}><Icon name="stop" size={12} />Stop</button>
        ) : null}
        {!live && answer.content ? (
          <button type="button" className="icon-button icon-button--small" onClick={copy} aria-label={copied ? "Copied" : "Copy answer"} data-tip={copied ? "Copied" : "Copy"}>
            <Icon name={copied ? "check" : "copy"} size={15} />
          </button>
        ) : null}
        {!live && onSave && answer.content && answer.status !== "failed" ? (
          <button type="button" className="icon-button icon-button--small" disabled={saved} aria-label={saved ? "Saved to notebook" : "Save to notebook"}
            data-tip={saved ? "Saved" : "Save to notebook"} onClick={async () => { if (await onSave()) setSaved(true); }}>
            <Icon name={saved ? "check" : "bookmark"} size={15} />
          </button>
        ) : null}
        {!live && onRetry && answer.status !== "failed" ? (
          <button type="button" className="icon-button icon-button--small" onClick={onRetry} aria-label="Regenerate answer" data-tip="Regenerate">
            <Icon name="refresh" size={15} />
          </button>
        ) : null}
      </div>
    </article>
  );
}

interface UserMessageProps {
  content: string;
  quote?: Asked | null | undefined;
  titleOf: (documentId: string) => string;
  onOpenQuote?: ((item: Quote) => void) | undefined;
  /** Attach this question's selections to the next one. */
  onReuse?: (() => void) | undefined;
  /** Offer to keep something from this message in memory (only while memory is on). */
  onRemember?: (() => void) | undefined;
  /** Replace this question (and the conversation after it) with new text. */
  onEdit?: ((text: string) => void) | undefined;
  /** Just sent: rises from the composer. */
  live?: boolean;
}

export function UserMessage({ content, quote, titleOf, onOpenQuote, onReuse, onRemember, onEdit, live = false }: UserMessageProps) {
  const selections = quote ? itemsOf(quote) : [];
  const single = selections.length === 1 ? selections[0] : undefined;
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(content);
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!editing || !field.current) return;
    const element = field.current;
    element.focus();
    element.setSelectionRange(element.value.length, element.value.length);
  }, [editing]);
  useEffect(() => {
    const element = field.current;
    if (!element) return;
    element.style.height = "0px";
    element.style.height = `${Math.min(element.scrollHeight, 320)}px`;
  }, [text, editing]);
  const save = () => {
    const next = text.trim();
    setEditing(false);
    if (next && next !== content.trim()) onEdit?.(next);
    else setText(content);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); save(); }
    if (event.key === "Escape") { event.preventDefault(); setText(content); setEditing(false); }
  };
  return (
    <article className={`message message--user${editing ? " message--editing" : ""}${live ? " message--sent" : ""}`}>
      <h2 className="visually-hidden">You said</h2>
      <div className="message__bubble-wrap">
        {single ? (
          <button type="button" className="message__quote" onClick={() => onOpenQuote?.(single)} disabled={!onOpenQuote}
            aria-label={`${single.kind === "figure" ? "Selected figure" : "Selected passage"}, page ${single.page}`}>
            {single.kind === "figure" ? <FigureCrop quote={single} /> : null}
            <span className="message__quote-meta">{titleOf(single.document_id) ? `${titleOf(single.document_id)} · ` : ""}{single.kind === "figure" ? "figure, " : ""}p. {single.page}</span>
            {single.text ? <span className="message__quote-text">{single.text}</span> : null}
          </button>
        ) : selections.length ? (
          <EvidenceList items={selections} titleOf={titleOf} onOpen={onOpenQuote} className="evidence-list evidence-list--message" />
        ) : null}
        {editing ? (
          <div className="message__edit">
            <label className="visually-hidden" htmlFor="edit-question">Edit question</label>
            <textarea id="edit-question" ref={field} value={text} onChange={(event) => setText(event.target.value)} onKeyDown={onKeyDown} maxLength={8000} />
            <div className="message__edit-actions">
              <span className="message__edit-hint">Later messages are replaced by the new answer.</span>
              <button type="button" className="button button--small button--ghost" onClick={() => { setText(content); setEditing(false); }}>Cancel</button>
              <button type="button" className="button button--small button--primary" onClick={save}>Send</button>
            </div>
          </div>
        ) : <p>{content}</p>}
        {(onEdit || onRemember || onReuse) && !editing ? (
          <div className="message__user-actions">
            {onReuse ? (
              <button type="button" className="icon-button icon-button--small" onClick={onReuse} aria-label="Attach these again" data-tip="Ask about these again">
                <Icon name="plus" size={14} /></button>
            ) : null}
            {onRemember ? (
              <button type="button" className="icon-button icon-button--small" onClick={onRemember} aria-label="Remember this" data-tip="Remember this">
                <Icon name="bookmark" size={14} /></button>
            ) : null}
            {onEdit ? (
              <button type="button" className="icon-button icon-button--small" onClick={() => { setText(content); setEditing(true); }}
                aria-label="Edit question" data-tip="Edit"><Icon name="edit" size={14} /></button>
            ) : null}
          </div>
        ) : null}
      </div>
    </article>
  );
}
