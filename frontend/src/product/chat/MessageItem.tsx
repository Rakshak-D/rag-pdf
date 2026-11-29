import { useState } from "react";
import type { Message, Notice, Source } from "../api/types";
import { messageForCode } from "../format";
import { Icon } from "../ui/Icon";
import { Markdown } from "./Markdown";

export interface AnswerView {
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
    case "no_citations": return "This answer does not cite the documents. Check the sources before relying on it.";
    case "answer_truncated": return "The answer reached the length limit and may be incomplete.";
    default: return null;
  }
}

interface AnswerProps {
  answer: AnswerView;
  onOpenSource: (source: Source) => void;
  activeSource: number | null;
  onRetry?: (() => void) | undefined;
  onStop?: (() => void) | undefined;
}

export function AssistantMessage({ answer, onOpenSource, activeSource, onRetry, onStop }: AnswerProps) {
  const [showAll, setShowAll] = useState(false);
  const [copied, setCopied] = useState(false);
  const cited = answer.sources.filter((source) => source.cited);
  const others = answer.sources.filter((source) => !source.cited);
  const visibleSources = cited.length ? (showAll ? [...cited, ...others] : cited) : (showAll ? answer.sources : []);
  const live = answer.status === "thinking" || answer.status === "writing";
  const notices = answer.notices.map(noticeText).filter((text): text is string => text !== null);
  // Documents behind the cited passages (or, without citations, the documents searched).
  const documentCount = new Set((cited.length ? cited : answer.sources).map((source) => source.document_id)).size;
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

  return (
    <article className="message message--assistant" aria-busy={live}>
      <div className="message__meta">
        {answer.mode === "documents" ? (
          <span className="grounding grounding--documents"><Icon name="file" size={14} />From your documents</span>
        ) : answer.mode === "general" ? (
          <span className="grounding"><Icon name="chat" size={14} />General answer · not from your documents</span>
        ) : null}
        {answer.model ? <span className="message__model">{answer.model}</span> : null}
      </div>

      {answer.content ? (
        <Markdown
          text={answer.content}
          sourceCount={answer.sources.length}
          onCitation={(n) => { const source = sourceByNumber.get(n); if (source) onOpenSource(source); }}
          citedLabel={(n) => { const source = sourceByNumber.get(n); return source ? `Source ${n}: ${source.document_title}, page ${source.page}` : `Source ${n}`; }}
        />
      ) : live ? (
        <p className="message__thinking" role="status">
          <span className="dots" aria-hidden="true"><i /><i /><i /></span>
          {answer.mode === "documents" ? "Reading the relevant passages…" : "Thinking…"}
        </p>
      ) : null}
      {answer.status === "writing" ? <span className="caret" aria-hidden="true" /> : null}

      {answer.status === "failed" ? (
        <div className="message__error" role="alert">
          <Icon name="alert" size={16} />
          <span>{answer.errorMessage ?? messageForCode(answer.errorCode)}</span>
          {onRetry ? <button type="button" className="button button--small" onClick={onRetry}>Try again</button> : null}
        </div>
      ) : null}
      {answer.status === "stopped" ? <p className="message__note">Stopped.</p> : null}
      {notices.length ? (
        <ul className="message__notices">{notices.map((text) => <li key={text}><Icon name="alert" size={14} />{text}</li>)}</ul>
      ) : null}

      {answer.sources.length && !live ? (
        <div className="sources">
          <div className="sources__head">
            <span>{cited.length ? `${cited.length} cited ${cited.length === 1 ? "passage" : "passages"}` : "Passages searched"}
              {documentCount > 1 ? `${cited.length ? " from" : " in"} ${documentCount} documents` : ""}</span>
            {(cited.length ? others.length > 0 : true) ? (
              <button type="button" className="link-button" aria-expanded={showAll} onClick={() => setShowAll((value) => !value)}>
                {showAll ? "Show fewer" : cited.length ? `Show ${others.length} more` : `Show ${answer.sources.length} passages`}
              </button>
            ) : null}
          </div>
          {visibleSources.length ? (
            <ol className="sources__list">
              {visibleSources.map((source) => (
                <li key={source.n}>
                  <button type="button" className={activeSource === source.n ? "source source--active" : "source"} onClick={() => onOpenSource(source)}
                    aria-label={`Open source ${source.n}: ${source.document_title}, page ${source.page}`}>
                    <span className="source__n">{source.n}</span>
                    <span className="source__body">
                      <span className="source__title">{source.document_title}<span className="source__page"> · p. {source.page}</span></span>
                      <span className="source__text">{source.text}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          ) : null}
        </div>
      ) : null}

      <div className="message__actions">
        {live && onStop ? (
          <button type="button" className="button button--small button--ghost" onClick={onStop}><Icon name="stop" size={14} />Stop</button>
        ) : null}
        {!live && answer.content ? (
          <button type="button" className="icon-button icon-button--small" onClick={copy} aria-label={copied ? "Copied" : "Copy answer"} title="Copy answer">
            <Icon name={copied ? "check" : "copy"} size={15} />
          </button>
        ) : null}
        {!live && onRetry && answer.status !== "failed" ? (
          <button type="button" className="icon-button icon-button--small" onClick={onRetry} aria-label="Regenerate answer" title="Regenerate answer">
            <Icon name="refresh" size={15} />
          </button>
        ) : null}
      </div>
    </article>
  );
}

export function UserMessage({ content }: { content: string }) {
  return (
    <article className="message message--user">
      <h2 className="visually-hidden">You said</h2>
      <p>{content}</p>
    </article>
  );
}
