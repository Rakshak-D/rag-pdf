import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { Asked, Conversation, LibraryDocument, Message, Quote, Source, ThinkingChoice } from "../api/types";
import { mergeAsked, withoutDocuments, withoutSelections } from "../collect/asked";
import { reconcileEvidence, useRemovedDocuments } from "../collect/availability";
import { CollectionTray } from "../collect/Evidence";
import { asAsked, itemsOf } from "../collect/store";
import { RememberDialog } from "./RememberDialog";
import { useAppData } from "../AppData";
import { errorText } from "../format";
import { Icon } from "../ui/Icon";
import { Composer } from "./Composer";
import { getDraft, setDraft, clearDraft, mergeText, restoreDraft, RESTORE_DRAFT, type Restore } from "./drafts";
import { LibraryPicker } from "./LibraryPicker";
import { AssistantMessage, UserMessage, answerFromMessage, type AnswerView } from "./MessageItem";
import { clearAnswer, isAnswering, startAnswer, stopAnswer, useLiveAnswers, type LiveAnswer } from "./streams";

export interface OpenSource {
  messageId: string;
  source: Source;
  sources: Source[];
}

/** What an empty conversation can offer: ask a suggested question, or add PDFs to it. */
export interface EmptyTools {
  ask: (question: string) => void;
  addFiles: (files: File[]) => void;
  pickFromLibrary: () => void;
  /** Choose the documents the new conversation answers from. */
  setDocuments: (ids: string[]) => void;
}

export interface PendingQuestion {
  id: number;
  text: string;
  quote: Asked | null;
}

interface ConversationViewProps {
  conversationId: string | null;
  /** Where unsent text is remembered ("new", "doc:<id>", or the conversation id). */
  draftKey: string;
  initialConversation?: Conversation | null;
  /** Documents attached to a conversation that does not exist yet. */
  initialDocuments?: string[];
  onCreated: (conversation: Conversation) => void;
  onConversation?: (conversation: Conversation | null) => void;
  onMissing?: () => void;
  onOpenSource: (open: OpenSource) => void;
  onOpenQuote?: (quote: Quote) => void;
  activeSource: { messageId: string; n: number } | null;
  /** What the next question is about, when the surrounding screen holds it (the reader does). */
  quote?: Asked | null;
  onQuoteChange?: (quote: Asked | null) => void;
  /** The draft that screen keeps its attachment in. */
  quoteKey?: string;
  /** A question to send right away (for example "Explain" on a selection). */
  pending?: PendingQuestion | null;
  /** Called once the pending question has been sent, so it is never sent twice. */
  onPendingSent?: (id: number) => void;
  hideDocuments?: boolean;
  empty?: ReactNode | ((attached: LibraryDocument[], ask: (question: string) => void) => ReactNode);
  emptyBelow?: ReactNode | ((attached: LibraryDocument[], tools: EmptyTools) => ReactNode);
  className?: string;
  focusKey?: string;
  autoFocus?: boolean;
}

/** Whether these stored messages, from `from` on, hold something a failed replacement must not cost
 *  (the server decides the same way): answer text, or later questions. */
function worthKeeping(messages: Message[], from: string): boolean {
  const at = messages.findIndex((message) => message.id === from);
  const replaced = at < 0 ? [] : messages.slice(at);
  return replaced.some((message) => message.role === "assistant" && message.content.trim() !== "")
    || replaced.filter((message) => message.role === "user").length > 1;
}

export function ConversationView(props: ConversationViewProps) {
  const { conversationId, draftKey, onCreated, onConversation, onMissing, onOpenSource, activeSource, pending } = props;
  // Held here when the surrounding screen does not hold it (full chat).
  const [ownQuote, setOwnQuote] = useState<Asked | null>(() => (props.onQuoteChange ? null : getDraft(draftKey).quote));
  const held = props.onQuoteChange !== undefined;
  const quote = held ? props.quote ?? null : ownQuote;
  const setQuote = props.onQuoteChange ?? setOwnQuote;
  // A thinking choice made here; otherwise the conversation's, otherwise the default.
  const [thinkingChoice, setThinkingChoice] = useState<ThinkingChoice | null>(null);
  const [remember, setRemember] = useState<string | null>(null);
  const { status, documents, documentsLoaded, uploadFiles, uploads, refreshConversations, notify } = useAppData();
  const liveAnswers = useLiveAnswers();
  const [conversation, setConversation] = useState<Conversation | null>(
    props.initialConversation && props.initialConversation.id === conversationId ? props.initialConversation : null);
  const [loading, setLoading] = useState(false);
  const initialDraft = getDraft(draftKey);
  const [text, setTextState] = useState(initialDraft.text);
  const [draftDocuments, setDraftDocuments] = useState<string[]>(() =>
    props.initialDocuments?.length ? props.initialDocuments : initialDraft.documents);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<Message | null>(null);
  // Whether there is more of the conversation below than the view shows.
  const [moreBelow, setMoreBelow] = useState(false);
  const lastTop = useRef(0);
  const scroller = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);
  const sentPending = useRef<number | null>(null);
  const live = conversationId ? liveAnswers.get(conversationId) : undefined;
  const uploadId = useId();

  useEffect(() => { if (!held) setDraft(draftKey, { quote: ownQuote }); }, [held, ownQuote, draftKey]);

  const setText = useCallback((value: string) => {
    setTextState(value);
    setDraft(draftKey, { text: value });
  }, [draftKey]);
  useEffect(() => { if (!conversationId) setDraft(draftKey, { documents: draftDocuments }); }, [conversationId, draftDocuments, draftKey]);

  const load = useCallback(async (id: string) => {
    try {
      const value = await api.conversation(id);
      setConversation(value);
      return value;
    } catch (error) {
      notify(errorText(error), "error");
      onMissing?.();
      return null;
    }
  }, [notify, onMissing]);

  // A conversation handed over at creation is shown at once but still fetched: the
  // handed-over copy can be stale (browser history keeps it across a reload).
  useEffect(() => {
    if (!conversationId) { setConversation(null); return; }
    const shown = conversation?.id === conversationId;
    if (!shown) setLoading(true);
    void load(conversationId).finally(() => setLoading(false));
    // Only the conversation being shown decides what is loaded.
  }, [conversationId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { onConversation?.(conversation); }, [conversation, onConversation]);
  const liveRef = useRef(live);
  liveRef.current = live;
  const conversationRef = useRef(conversation);
  conversationRef.current = conversation;

  /** An edit or regeneration that ended without taking the stored exchange's place: say so, and
   *  give an edited question back to the message box, still as an edit. */
  const reportKept = useCallback((ended: LiveAnswer, before: Message[], after: Conversation) => {
    const target = ended.replacing;
    if (!target || !worthKeeping(before, target) || !after.messages.some((message) => message.id === target)) return;
    const reason = ended.phase === "stopped" ? "Stopped." : ended.error?.message ?? "The new answer could not be written.";
    notify(`${reason} Your previous answer is unchanged.`, ended.phase === "failed" ? "error" : "info");
    if (ended.question) restoreDraft({ key: draftKey, text: ended.question, quote: null, edit: target });
  }, [draftKey, notify]);

  // When a streamed answer settles, replace the live view with the stored conversation.
  const phase = live?.phase;
  useEffect(() => {
    if (!conversationId || !phase || !["done", "failed", "stopped"].includes(phase)) return;
    const ended = liveRef.current;
    const before = conversationRef.current?.messages ?? [];
    const timer = window.setTimeout(() => {
      void load(conversationId).then((after) => {
        if (ended && after) reportKept(ended, before, after);
        clearAnswer(conversationId);
        void refreshConversations();
      });
    }, phase === "stopped" ? 400 : 0);
    return () => window.clearTimeout(timer);
  }, [conversationId, phase, load, refreshConversations, reportKept]);

  const byId = useMemo(() => new Map(documents.map((doc) => [doc.id, doc])), [documents]);
  const attached: LibraryDocument[] = useMemo(() => {
    const ids = conversation ? conversation.documents.map((doc) => doc.id) : draftDocuments;
    const fallback = new Map((conversation?.documents ?? []).map((doc) => [doc.id, doc]));
    return ids.map((id) => byId.get(id) ?? fallback.get(id)).filter((doc): doc is LibraryDocument => doc !== undefined);
  }, [byId, conversation, draftDocuments]);

  const setAttached = useCallback(async (ids: string[]) => {
    if (conversation) {
      try {
        setConversation(await api.setConversationDocuments(conversation.id, ids));
        void refreshConversations();
      } catch (error) {
        notify(errorText(error), "error");
      }
    } else {
      setDraftDocuments(ids);
    }
  }, [conversation, notify, refreshConversations]);

  const onFiles = useCallback(async (files: File[]) => {
    const added = await uploadFiles(files);
    if (added.length) await setAttached([...new Set([...attached.map((doc) => doc.id), ...added.map((doc) => doc.id)])]);
  }, [attached, setAttached, uploadFiles]);

  const answering = conversationId ? isAnswering(conversationId) && live !== undefined : false;
  const blockedReason = status === null ? null
    : status.generation?.model ? (status.generation.has_key ? null : "Enter your provider key in Settings.")
    : !status.ollama.reachable ? "Ollama is not running. Choose an answer provider in Settings."
      : !status.chat_model.name ? "No chat model is available. Choose or install one in Settings." : null;

  const ensureConversation = useCallback(async (extra: string[] = []): Promise<string | null> => {
    if (conversation) return conversation.id;
    if (conversationId) return conversationId; // still loading; it exists on the server
    try {
      const created = await api.createConversation([...new Set([...draftDocuments, ...extra])]);
      setConversation(created);
      // The conversation gets its own draft: what was typed or attached while it was being made goes with it.
      const unsent = getDraft(draftKey);
      setDraft(created.id, { text: unsent.text, quote: unsent.quote });
      clearDraft(draftKey);
      onCreated(created);
      return created.id;
    } catch (error) {
      notify(errorText(error), "error");
      return null;
    }
  }, [conversation, conversationId, draftDocuments, draftKey, notify, onCreated]);

  /* One lifecycle for every question, wherever it was asked from (the message box, Explain, a quick
   * Compare, a suggestion):
   *   - when it is dispatched, what it is about leaves the message box, and only that;
   *   - once the server accepts it, those selections belong to its message;
   *   - if it cannot be sent or is rejected, it comes back to the message box as one draft,
   *     added to whatever has been typed or attached since. */
  const quoteRef = useRef(quote);
  quoteRef.current = quote;
  const setQuoteRef = useRef(setQuote);
  setQuoteRef.current = setQuote;
  const changeQuote = useCallback((next: Asked | null) => {
    quoteRef.current = next;
    setQuoteRef.current(next);
  }, []);
  const quoteHolder = props.quoteKey;
  const giveBack = useCallback((key: string, question: string, asked: Asked | null) => {
    restoreDraft({ key, text: question, quote: asked, ...(quoteHolder ? { quoteKey: quoteHolder } : {}) });
  }, [quoteHolder]);

  useEffect(() => {
    const onRestore = (event: Event) => {
      const { key, text: written, quote: returned, edit: edited } = (event as CustomEvent<Restore>).detail;
      if (key !== draftKey) return;
      setTextState((current) => mergeText(current, written));
      if (returned) changeQuote(mergeAsked(quoteRef.current, returned));
      const target = edited ? conversationRef.current?.messages.find((message) => message.id === edited) : undefined;
      if (target) setEditTarget(target);
    };
    window.addEventListener(RESTORE_DRAFT, onRestore);
    return () => window.removeEventListener(RESTORE_DRAFT, onRestore);
  }, [draftKey, changeQuote]);

  const ask = useCallback(async (question: string, askQuote: Asked | null) => {
    if (blockedReason !== null || (conversationId !== null && isAnswering(conversationId))) {
      giveBack(draftKey, question, askQuote);
      notify(`${blockedReason ?? "An answer is still being written."} Your question is in the message box.`);
      return;
    }
    const left = withoutSelections(quoteRef.current, askQuote);
    if (left !== quoteRef.current) changeQuote(left);
    const id = await ensureConversation(askQuote ? [...new Set(itemsOf(askQuote).map((item) => item.document_id))] : []);
    if (!id) { giveBack(draftKey, question, askQuote); return; }
    stickToBottom.current = true;
    void startAnswer(id, question, { quote: askQuote, thinking: thinkingChoice, onSettled: () => void refreshConversations(),
      // A new conversation is shown under its own draft key by the time the request can fail.
      onRejected: (message) => { giveBack(conversationId ? draftKey : id, question, askQuote); notify(message, "error"); },
      // The server has named the conversation by now: show that name in the header too.
      onAccepted: () => { void refreshConversations(); void api.conversation(id).then((value) => setConversation(value)).catch(() => undefined); } });
  }, [blockedReason, ensureConversation, refreshConversations, thinkingChoice, conversationId, draftKey, giveBack, changeQuote, notify]);

  const send = async () => {
    const question = text.trim();
    if (!question) return;
    setText("");
    if (editTarget && conversation) {
      const target = editTarget;
      setEditTarget(null);
      stickToBottom.current = true;
      void startAnswer(conversation.id, question, { edit: target.id, replacing: target.id, quote: target.quote ?? null,
        onSettled: () => void refreshConversations() });
      return;
    }
    await ask(question, quote ?? null);
  };

  // A question handed over by the surrounding screen (for example "Explain this passage"). It waits only
  // while the conversation loads; if it cannot be sent then, it is put in the message box.
  useEffect(() => {
    if (!pending || sentPending.current === pending.id || status === null) return;
    if (conversationId && conversation?.id !== conversationId) return;
    sentPending.current = pending.id;
    props.onPendingSent?.(pending.id);
    void ask(pending.text, pending.quote);
  }, [pending, ask, conversationId, conversation, status]); // eslint-disable-line react-hooks/exhaustive-deps

  // Nothing waiting to be sent may point at a document that has been removed from the library.
  const removed = useRemovedDocuments();
  useEffect(() => {
    if (!documentsLoaded) return;
    const library = new Set(documents.map((doc) => doc.id));
    if (quote && itemsOf(quote).some((item) => !library.has(item.document_id))) void reconcileEvidence(library, () => undefined);
    const kept = withoutDocuments(quote, removed);
    if (kept !== quote) {
      changeQuote(kept);
      notify("Removed an attachment: its document is no longer in the library.");
    }
    if (draftDocuments.some((id) => removed.has(id))) setDraftDocuments(draftDocuments.filter((id) => !removed.has(id)));
  }, [removed, quote, draftDocuments, documents, documentsLoaded, changeQuote, notify]);

  const stored = conversation?.messages ?? [];
  const liveActive = live !== undefined && live.conversationId === conversation?.id;
  // Stored messages, minus the live exchange's own rows and anything it replaces.
  let shown: Message[] = stored;
  if (liveActive) {
    const cut = live.replacing ? stored.findIndex((message) => message.id === live.replacing) : -1;
    if (cut >= 0) shown = stored.slice(0, cut);
    else if (live.question === "") {
      const lastUser = [...stored].reverse().findIndex((message) => message.role === "user");
      if (lastUser >= 0) shown = stored.slice(0, stored.length - 1 - lastUser);
    }
    shown = shown.filter((message) => message.id !== live.userMessageId && message.id !== live.messageId && message.status !== "streaming");
    // Loaded before the server confirmed the question: drop the stored copy the live view repeats.
    const tail = shown[shown.length - 1];
    if (!live.userMessageId && tail?.role === "user" && tail.content === live.question) shown = shown.slice(0, -1);
  }
  const userMessages = stored.filter((message) => message.role === "user");
  const lastQuestion = userMessages[userMessages.length - 1];
  const liveQuestion = liveActive ? (live.question || lastQuestion?.content || "") : null;
  const liveQuote = liveActive ? (live.quote ?? (live.question === "" ? lastQuestion?.quote ?? null : null)) : null;
  const liveAnswer: AnswerView | null = liveActive ? (live.final ? answerFromMessage(live.final) : {
    id: live.messageId ?? "live",
    content: live.content,
    mode: live.mode,
    model: live.model,
    sources: live.sources,
    notices: live.notices,
    ...(live.checking ? { checking: live.checking } : {}),
    ...(live.activity ? { activity: live.activity } : {}),
    thinking: live.thought,
    thinkingMs: live.thoughtMs,
    thinkingSince: live.thinkingSince,
    status: live.phase === "writing" ? "writing" : live.phase === "failed" ? "failed" : live.phase === "stopped" ? "stopped" : "thinking",
    errorCode: live.error?.code ?? null,
    errorMessage: live.error?.message ?? null,
  }) : null;

  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && stickToBottom.current) element.scrollTop = element.scrollHeight;
  }, [shown.length, liveAnswer?.content, liveAnswer?.status, conversation?.id]);

  const measure = useCallback(() => {
    const element = scroller.current;
    if (element) setMoreBelow(element.scrollHeight - element.clientHeight - element.scrollTop > 120);
  }, []);
  // Content changes size without any scrolling (an answer replacing its placeholder, a picture
  // loading, a panel opening): follow it if following, and measure again either way.
  useEffect(() => {
    const element = scroller.current;
    if (!element || typeof ResizeObserver !== "function") return undefined;
    const observer = new ResizeObserver(() => {
      if (stickToBottom.current) element.scrollTop = element.scrollHeight;
      measure();
    });
    observer.observe(element);
    const messages = element.querySelector(".messages");
    if (messages) observer.observe(messages);
    return () => observer.disconnect();
  }, [measure]);
  useEffect(measure);

  const empty = !loading && shown.length === 0 && !liveActive;
  const home = empty && props.emptyBelow !== undefined;
  const lastAssistantId = [...shown].reverse().find((message) => message.role === "assistant")?.id;
  // A removed document keeps its name where history refers to it: answers and attachments recorded it.
  const recordedTitle = (id: string) => stored.flatMap((message) => [...message.sources,
    ...(message.quote ? itemsOf(message.quote) : [])]).find((item) => item.document_id === id && item.document_title)?.document_title;
  const titleOf = (id: string) => {
    const current = byId.get(id)?.title;
    if (current) return current;
    const name = conversation?.documents.find((doc) => doc.id === id)?.title ?? recordedTitle(id);
    if (!documentsLoaded) return name ?? "";
    return name ? `${name} (removed)` : "Removed document";
  };

  const retry = () => {
    if (!conversation || answering) return;
    stickToBottom.current = true;
    const target = [...stored].reverse().find((message) => message.role === "user");
    void startAnswer(conversation.id, "", { retry: true, replacing: target?.id ?? null, onSettled: () => void refreshConversations() });
  };
  const edit = (message: Message) => (next: string) => {
    if (!conversation || answering) return;
    stickToBottom.current = true;
    void startAnswer(conversation.id, next, { edit: message.id, replacing: message.id, quote: message.quote ?? null,
      onSettled: () => void refreshConversations() });
  };
  const saveAnswer = (message: { id: string; content: string; sources: Source[] }) => async () => {
    try {
      await api.createNote({ kind: "answer", body: message.content, conversation_id: conversation?.id ?? null,
        message_id: message.id, sources: message.sources.filter((source) => source.cited) });
      notify("Saved to your notebook.");
      return true;
    } catch (error) {
      notify(errorText(error), "error");
      return false;
    }
  };
  const editLast = lastQuestion && !answering ? () => {
    setEditTarget(lastQuestion);
    setText(lastQuestion.content);
  } : undefined;

  // Stored messages do not change while an answer streams: build them once per change of the
  // conversation, so each streamed update re-renders only the live answer. Handlers are read
  // through a ref at call time, so they are always current.
  const handlers = useRef({ edit, retry, saveAnswer, onOpenSource, onOpenQuote: props.onOpenQuote, titleOf });
  handlers.current = { edit, retry, saveAnswer, onOpenSource, onOpenQuote: props.onOpenQuote, titleOf };
  const shownKey = shown.map((message) => `${message.id}:${message.status}`).join(",");
  const storedMessages = useMemo(() => shown.map((message) => message.role === "user"
    ? <UserMessage key={message.id} content={message.content} quote={message.quote ?? null}
        titleOf={(id: string) => handlers.current.titleOf(id)}
        onReuse={message.quote ? () => setQuoteRef.current(message.quote as Asked) : undefined}
        onOpenQuote={handlers.current.onOpenQuote ? (item: Quote) => handlers.current.onOpenQuote?.(item) : undefined}
        onRemember={status?.memory_enabled ? () => setRemember(message.content) : undefined}
        onEdit={!liveActive ? (next: string) => handlers.current.edit(message)(next) : undefined} />
    : <AssistantMessage
        key={message.id}
        answer={answerFromMessage(message)}
        activeSource={activeSource?.messageId === message.id ? activeSource.n : null}
        onOpenSource={(source) => handlers.current.onOpenSource({ messageId: message.id, source, sources: message.sources })}
        onRetry={message.id === lastAssistantId && !liveActive ? () => handlers.current.retry() : undefined}
        onSave={() => handlers.current.saveAnswer(message)()}
      />),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [conversation, shownKey, activeSource?.messageId, activeSource?.n, liveActive, lastAssistantId, byId, status?.memory_enabled, documentsLoaded]);

  return (
    <div className={`conversation${empty ? " conversation--empty" : ""}${home ? " conversation--home" : ""}${props.className ? ` ${props.className}` : ""}`}>
      <div className="conversation__scroll" ref={scroller} onScroll={(event) => {
        const element = event.currentTarget;
        const atBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 80;
        // Only scrolling up stops the following. Text arriving can leave the bottom behind for a
        // moment, which is not the reader moving away.
        if (atBottom) stickToBottom.current = true;
        else if (element.scrollTop < lastTop.current - 2) stickToBottom.current = false;
        lastTop.current = element.scrollTop;
        measure();
      }}>
        {loading ? <div className="chat__loading" role="status"><span className="spinner" aria-hidden="true" />Loading conversation…</div> : null}
        {empty ? (typeof props.empty === "function" ? props.empty(attached, (question) => void ask(question, null)) : props.empty) : null}
        <div className="messages">
          {storedMessages}
          {liveActive && liveQuestion ? (
            <UserMessage content={liveQuestion} quote={liveQuote} titleOf={titleOf} live />
          ) : null}
          {liveAnswer ? (
            <AssistantMessage
              answer={liveAnswer}
              activeSource={activeSource?.messageId === liveAnswer.id ? activeSource.n : null}
              onOpenSource={(source) => onOpenSource({ messageId: liveAnswer.id, source, sources: liveAnswer.sources })}
              onStop={conversation ? () => stopAnswer(conversation.id) : undefined}
            />
          ) : null}
        </div>
      </div>
      {moreBelow && !empty ? (
        <button type="button" className="jump-latest" onClick={() => {
          const element = scroller.current;
          if (!element) return;
          stickToBottom.current = true;
          element.scrollTo({ top: element.scrollHeight, behavior: "smooth" });
        }}>
          <Icon name="arrowDown" size={15} />{answering ? "Follow the answer" : "Latest"}
        </button>
      ) : null}

      <div className="conversation__composer">
        {!props.hideDocuments ? (
          <CollectionTray className="collection--composer" onOpen={props.onOpenQuote} onAsk={(items, question) => {
            const asked = asAsked(items);
            if (!asked) return;
            // A quick question goes straight out; it is never also left in the message box.
            if (question) void ask(question, asked);
            else changeQuote(asked);
          }} />
        ) : null}
        {editTarget ? (
          <div className="composer__editing" role="status">
            <Icon name="edit" size={14} />Editing your last question. Sending replaces it and its answer.
            <button type="button" className="link-button" onClick={() => { setEditTarget(null); setText(""); }}>Cancel</button>
          </div>
        ) : null}
        <Composer
          value={text}
          onChange={setText}
          onSubmit={() => void send()}
          onStop={() => { if (conversation) stopAnswer(conversation.id); }}
          answering={answering}
          documents={attached}
          uploading={uploads.length}
          onRemoveDocument={(id) => void setAttached(attached.map((doc) => doc.id).filter((value) => value !== id))}
          onFiles={(files) => void onFiles(files)}
          onPickFromLibrary={() => setPickerOpen(true)}
          blockedReason={blockedReason}
          setupVisible={home}
          autoFocus={props.autoFocus ?? !conversationId}
          quote={quote}
          titleOf={titleOf}
          onQuoteChange={setQuote}
          thinking={thinkingChoice ?? conversation?.thinking ?? status?.thinking ?? "off"}
          onThinking={setThinkingChoice}
          onEditLast={editLast}
          {...(props.hideDocuments ? { hideDocuments: true } : {})}
          {...(props.focusKey ? { focusKey: props.focusKey } : {})}
        />
      </div>
      {empty && props.emptyBelow ? <div className="conversation__below">{typeof props.emptyBelow === "function" ? props.emptyBelow(attached, {
        ask: (question) => void ask(question, null), addFiles: (files) => void onFiles(files), pickFromLibrary: () => setPickerOpen(true),
        setDocuments: (ids) => void setAttached(ids),
      }) : props.emptyBelow}</div> : null}

      <RememberDialog text={remember} onClose={() => setRemember(null)} />

      <LibraryPicker
        open={pickerOpen}
        documents={documents}
        selected={attached.map((doc) => doc.id)}
        onClose={() => setPickerOpen(false)}
        onConfirm={(ids) => { setPickerOpen(false); void setAttached(ids); }}
        onUpload={() => { setPickerOpen(false); document.getElementById(uploadId)?.click(); }}
      />
      <input id={uploadId} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(event) => {
        const files = Array.from(event.target.files ?? []);
        event.target.value = "";
        if (files.length) void onFiles(files);
      }} />
    </div>
  );
}
