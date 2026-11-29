import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { Conversation, LibraryDocument, Message, Source } from "../api/types";
import { useAppData } from "../AppData";
import { documentState, errorText } from "../format";
import { Confirm, Dialog } from "../ui/Dialog";
import { Icon } from "../ui/Icon";
import { Menu } from "../ui/Menu";
import { SetupChecklist } from "../settings/SetupChecklist";
import { Composer } from "./Composer";
import { LibraryPicker } from "./LibraryPicker";
import { AssistantMessage, UserMessage, answerFromMessage, type AnswerView } from "./MessageItem";
import { SourcePanel } from "./SourcePanel";
import { clearAnswer, isAnswering, startAnswer, stopAnswer, useLiveAnswers } from "./streams";

interface OpenSource {
  messageId: string;
  source: Source;
  sources: Source[];
}

export function ChatScreen() {
  const { conversationId } = useParams<{ conversationId: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const { status, documents, uploadFiles, uploads, refreshConversations, notify } = useAppData();
  const liveAnswers = useLiveAnswers();
  const live = conversationId ? liveAnswers.get(conversationId) : undefined;
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [loading, setLoading] = useState(false);
  const [draftDocuments, setDraftDocuments] = useState<string[]>(() => {
    const state = location.state as { attach?: string[] } | null;
    return Array.isArray(state?.attach) ? state.attach : [];
  });
  const [text, setText] = useState("");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [openSource, setOpenSource] = useState<OpenSource | null>(null);
  const [pendingRetry, setPendingRetry] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);
  const fileInput = useRef<HTMLInputElement>(null);

  // A conversation opened with documents from the Library ("Ask about this").
  useEffect(() => {
    const state = location.state as { attach?: string[] } | null;
    if (!conversationId && Array.isArray(state?.attach)) setDraftDocuments(state.attach);
  }, [conversationId, location.state]);

  const load = useCallback(async (id: string) => {
    try {
      const value = await api.conversation(id);
      setConversation(value);
      return value;
    } catch (error) {
      notify(errorText(error), "error");
      navigate("/", { replace: true });
      return null;
    }
  }, [navigate, notify]);

  useEffect(() => {
    setOpenSource(null);
    stickToBottom.current = true;
    if (!conversationId) { setConversation(null); return; }
    if (conversation?.id === conversationId) return;
    setLoading(true);
    setConversation(null);
    void load(conversationId).finally(() => setLoading(false));
    // Only a route change should trigger a load; `conversation` is read, not tracked.
  }, [conversationId]); // eslint-disable-line react-hooks/exhaustive-deps

  // When a streamed answer settles, replace the live view with the stored conversation.
  const phase = live?.phase;
  useEffect(() => {
    if (!conversationId || !phase || !["done", "failed", "stopped"].includes(phase)) return;
    const timer = window.setTimeout(() => {
      void load(conversationId).then(() => {
        clearAnswer(conversationId);
        setPendingRetry(false);
        void refreshConversations();
      });
    }, phase === "stopped" ? 400 : 0);
    return () => window.clearTimeout(timer);
  }, [conversationId, phase, load, refreshConversations]);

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

  const answering = conversationId ? isAnswering(conversationId) && live !== undefined && ["sending", "thinking", "writing"].includes(live.phase) : false;

  const send = async () => {
    const question = text.trim();
    if (!question) return;
    let id = conversation?.id;
    if (!id) {
      try {
        const created = await api.createConversation(draftDocuments);
        id = created.id;
        setConversation(created);
        setDraftDocuments([]);
        navigate(`/c/${created.id}`);
      } catch (error) {
        notify(errorText(error), "error");
        return;
      }
    }
    setText("");
    stickToBottom.current = true;
    void startAnswer(id, question, { onSettled: () => void refreshConversations() });
    void refreshConversations();
  };

  const retry = () => {
    if (!conversation || answering) return;
    setPendingRetry(true);
    stickToBottom.current = true;
    void startAnswer(conversation.id, "", { retry: true });
  };

  // Messages shown: stored ones, minus the pair being regenerated, plus the live exchange.
  const stored = conversation?.messages ?? [];
  const liveActive = live !== undefined && live.conversationId === conversation?.id;
  let shown: Message[] = stored;
  if (liveActive && (pendingRetry || live.question === "")) {
    const lastUser = [...stored].reverse().findIndex((message) => message.role === "user");
    if (lastUser >= 0) shown = stored.slice(0, stored.length - 1 - lastUser);
  }
  const lastQuestion = [...stored].reverse().find((message) => message.role === "user")?.content ?? "";
  const liveQuestion = liveActive ? (live.question || lastQuestion) : null;
  const liveAnswer: AnswerView | null = liveActive ? (live.final ? answerFromMessage(live.final) : {
    id: live.messageId ?? "live",
    content: live.content,
    mode: live.mode,
    model: live.model,
    sources: live.sources,
    notices: live.notices,
    status: live.phase === "writing" ? "writing" : live.phase === "failed" ? "failed" : live.phase === "stopped" ? "stopped" : "thinking",
    errorCode: live.error?.code ?? null,
    errorMessage: live.error?.message ?? null,
  }) : null;

  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && stickToBottom.current) element.scrollTop = element.scrollHeight;
  }, [shown.length, liveAnswer?.content, liveAnswer?.status, conversation?.id]);

  const blockedReason = status === null ? null
    : !status.ollama.reachable ? "Ollama is not running. Start Ollama to chat."
      : !status.chat_model.name ? "No chat model is available. Choose or install one in Settings." : null;

  const empty = !loading && shown.length === 0 && !liveActive;
  const lastAssistantId = [...shown].reverse().find((message) => message.role === "assistant")?.id;
  const readyDocuments = documents.filter((doc) => documentState(doc).tone === "ready").slice(0, 4);

  const openSourceFor = (messageId: string, sources: Source[]) => (source: Source) => setOpenSource({ messageId, source, sources });

  return (
    <div className={openSource ? "chat chat--with-panel" : "chat"}>
      <div className="chat__main">
        <header className="screen-header">
          <h1 className="screen-header__title">{conversation ? conversation.title : "New chat"}</h1>
          {conversation ? (
            <Menu label="Conversation options" items={[
              { label: "Rename", icon: "pencil", onSelect: () => setRenaming(conversation.title) },
              { label: "Delete conversation", icon: "trash", danger: true, onSelect: () => setConfirmDelete(true) },
            ]} />
          ) : null}
        </header>

        <div className="chat__scroll" ref={scroller} onScroll={(event) => {
          const element = event.currentTarget;
          stickToBottom.current = element.scrollHeight - element.scrollTop - element.clientHeight < 80;
        }}>
          {loading ? <div className="chat__loading" role="status"><span className="spinner" aria-hidden="true" />Loading conversation…</div> : null}
          {empty ? (
            <div className="welcome">
              <h2 className="welcome__title">{attached.length ? "Ask about your documents" : "What would you like to know?"}</h2>
              <p className="welcome__text">
                {attached.length
                  ? "Answers will come only from the attached documents, with citations you can check against the original pages."
                  : "Chat freely, or attach PDFs to get answers grounded in your own documents, with citations."}
              </p>
              <SetupChecklist />
              {!attached.length ? (
                <div className="welcome__actions">
                  <button type="button" className="button" onClick={() => fileInput.current?.click()}><Icon name="upload" size={16} />Upload PDF</button>
                  {documents.length ? <button type="button" className="button" onClick={() => setPickerOpen(true)}><Icon name="library" size={16} />Choose from library</button> : null}
                </div>
              ) : null}
              {!attached.length && readyDocuments.length ? (
                <div className="welcome__recent">
                  <h3>Recent documents</h3>
                  <ul>
                    {readyDocuments.map((doc) => (
                      <li key={doc.id}>
                        <button type="button" className="recent-doc" onClick={() => void setAttached([doc.id])}>
                          <Icon name="file" size={16} />
                          <span>{doc.title}</span>
                          <span className="recent-doc__meta">{doc.page_count} {doc.page_count === 1 ? "page" : "pages"}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              <input ref={fileInput} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(event) => {
                const files = Array.from(event.target.files ?? []);
                event.target.value = "";
                if (files.length) void onFiles(files);
              }} />
            </div>
          ) : null}

          <div className="messages">
            {shown.map((message) => message.role === "user"
              ? <UserMessage key={message.id} content={message.content} />
              : <AssistantMessage
                  key={message.id}
                  answer={answerFromMessage(message)}
                  activeSource={openSource?.messageId === message.id ? openSource.source.n : null}
                  onOpenSource={openSourceFor(message.id, message.sources)}
                  onRetry={message.id === lastAssistantId && !liveActive ? retry : undefined}
                />)}
            {liveActive && liveQuestion ? <UserMessage content={liveQuestion} /> : null}
            {liveAnswer ? (
              <AssistantMessage
                answer={liveAnswer}
                activeSource={openSource?.messageId === liveAnswer.id ? openSource.source.n : null}
                onOpenSource={openSourceFor(liveAnswer.id, liveAnswer.sources)}
                onStop={conversation ? () => stopAnswer(conversation.id) : undefined}
              />
            ) : null}
          </div>
        </div>

        <div className="chat__composer">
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
            autoFocus={!conversationId}
          />
        </div>
      </div>

      {openSource ? (
        <SourcePanel
          source={openSource.source}
          sources={openSource.sources}
          documents={documents}
          onSelect={(source) => setOpenSource({ ...openSource, source })}
          onClose={() => setOpenSource(null)}
        />
      ) : null}

      <LibraryPicker
        open={pickerOpen}
        documents={documents}
        selected={attached.map((doc) => doc.id)}
        onClose={() => setPickerOpen(false)}
        onConfirm={(ids) => { setPickerOpen(false); void setAttached(ids); }}
        onUpload={() => { setPickerOpen(false); fileInput.current?.click(); }}
      />

      <Dialog
        open={renaming !== null}
        title="Rename conversation"
        onClose={() => setRenaming(null)}
        actions={<>
          <button type="button" className="button button--ghost" onClick={() => setRenaming(null)}>Cancel</button>
          <button type="submit" form="rename-conversation" className="button button--primary">Save</button>
        </>}
      >
        <form id="rename-conversation" onSubmit={async (event) => {
          event.preventDefault();
          if (!conversation || !renaming?.trim()) return;
          try {
            setConversation(await api.renameConversation(conversation.id, renaming.trim()));
            void refreshConversations();
            setRenaming(null);
          } catch (error) { notify(errorText(error), "error"); }
        }}>
          <label className="field">
            <span className="field__label">Title</span>
            <input value={renaming ?? ""} maxLength={120} onChange={(event) => setRenaming(event.target.value)} autoFocus />
          </label>
        </form>
      </Dialog>

      <Confirm
        open={confirmDelete}
        title="Delete this conversation?"
        body={<p className="dialog__text">The messages will be deleted. Documents stay in your library.</p>}
        confirmLabel="Delete"
        danger
        onCancel={() => setConfirmDelete(false)}
        onConfirm={async () => {
          setConfirmDelete(false);
          if (!conversation) return;
          stopAnswer(conversation.id);
          try {
            await api.deleteConversation(conversation.id);
            clearAnswer(conversation.id);
            void refreshConversations();
            navigate("/", { replace: true });
          } catch (error) { notify(errorText(error), "error"); }
        }}
      />
    </div>
  );
}
