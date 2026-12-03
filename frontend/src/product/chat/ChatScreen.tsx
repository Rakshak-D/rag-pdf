import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { Conversation } from "../api/types";
import { useAppData } from "../AppData";
import { errorText } from "../format";
import { AnimatedTitle } from "../ui/AnimatedTitle";
import { Cover } from "../ui/Cover";
import { Confirm } from "../ui/Dialog";
import { download } from "../ui/download";
import { Header } from "../ui/Header";
import { Menu } from "../ui/Menu";
import { ConversationView, type OpenSource } from "./ConversationView";
import { clearDraft } from "./drafts";
import { HomeBelow, HomeIntro } from "./Home";
import { SourcePanel } from "./SourcePanel";
import { clearAnswer, isFreshTitle, onTitle, stopAnswer } from "./streams";

interface ChatState {
  attach?: string[];
  conversation?: Conversation;
  fresh?: number;
}

/** One screen per conversation: a new chat and each stored conversation get their own state. */
export function ChatRoute() {
  const { conversationId } = useParams<{ conversationId: string }>();
  const location = useLocation();
  const state = location.state as ChatState | null;
  return <ChatScreen key={conversationId ?? `new-${state?.fresh ?? 0}-${state?.attach?.join(",") ?? ""}`} />;
}

export function ChatScreen() {
  const { conversationId } = useParams<{ conversationId: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const state = location.state as ChatState | null;
  const { documents, refreshConversations, notify } = useAppData();
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [liveTitle, setLiveTitle] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [openSource, setOpenSource] = useState<OpenSource | null>(null);
  const titleInput = useRef<HTMLInputElement>(null);
  // "New chat" always starts empty, whatever was typed before.
  useState(() => { if (!conversationId && (state?.fresh || state?.attach)) clearDraft("new"); return null; });

  useEffect(() => onTitle((id, title) => { if (id === conversationId) setLiveTitle(title); }), [conversationId]);
  useEffect(() => { if (renaming !== null) { titleInput.current?.focus(); titleInput.current?.select(); } }, [renaming !== null]); // eslint-disable-line react-hooks/exhaustive-deps

  const onCreated = useCallback((created: Conversation) => {
    navigate(`/c/${created.id}`, { state: { conversation: created } });
  }, [navigate]);
  const onMissing = useCallback(() => navigate("/", { replace: true }), [navigate]);

  const title = liveTitle ?? conversation?.title ?? "";
  const saveTitle = async () => {
    const next = renaming?.trim();
    setRenaming(null);
    if (!conversation || !next || next === title) return;
    try {
      setConversation(await api.renameConversation(conversation.id, next));
      setLiveTitle(null);
      void refreshConversations();
    } catch (error) { notify(errorText(error), "error"); }
  };
  const docs = conversation?.documents ?? [];

  return (
    <div className={openSource ? "chat chat--with-panel" : "chat"}>
      <div className="chat__main">
        {conversation ? (
          <Header
            className="chat-head"
            title={renaming !== null ? (
              <input ref={titleInput} className="chat-head__input" value={renaming} maxLength={120} aria-label="Conversation title"
                onChange={(event) => setRenaming(event.target.value)} onBlur={() => void saveTitle()}
                onKeyDown={(event) => {
                  if (event.key === "Enter") { event.preventDefault(); void saveTitle(); }
                  if (event.key === "Escape") { event.preventDefault(); setRenaming(null); }
                }} />
            ) : (
              <button type="button" className="chat-head__title" onClick={() => setRenaming(title)} data-tip="Rename">
                <AnimatedTitle text={title} fresh={isFreshTitle(conversation.id) && liveTitle === null} />
              </button>
            )}
            meta={docs.length ? (
              <span className="chat-head__scope">
                <span className="cover-stack" aria-hidden="true">{docs.slice(0, 3).map((doc) => <Cover key={doc.id} document={doc} size="tiny" />)}</span>
                <span className="chat-head__scope-name">{docs.length === 1 ? docs[0]?.title : `${docs.length} documents`}</span>
              </span>
            ) : "General chat"}
            actions={
              <Menu label="Conversation options" items={[
                { label: "Rename", icon: "pencil", onSelect: () => setRenaming(title) },
                { label: "Name automatically", icon: "bulb", onSelect: async () => {
                  try { const named = await api.nameConversation(conversation.id); setConversation(named); setLiveTitle(named.title); void refreshConversations(); }
                  catch (error) { notify(errorText(error), "error"); }
                } },
                { label: "Export as Markdown", icon: "download", onSelect: () => download(api.exportConversationUrl(conversation.id)) },
                { label: "Delete conversation", icon: "trash", danger: true, divider: true, onSelect: () => setConfirmDelete(true) },
              ]} />
            }
          />
        ) : <h1 className="visually-hidden">New chat</h1>}
        <ConversationView
          conversationId={conversationId ?? null}
          draftKey={conversationId ?? "new"}
          initialConversation={state?.conversation ?? null}
          {...(state?.attach ? { initialDocuments: state.attach } : {})}
          onCreated={onCreated}
          onConversation={setConversation}
          onMissing={onMissing}
          onOpenSource={setOpenSource}
          onOpenQuote={(quote) => navigate(`/documents/${quote.document_id}?page=${quote.page}`, {
            state: { highlight: { page: quote.page, rects: quote.rects, figure: quote.kind === "figure", shape: quote.shape } } })}
          activeSource={openSource ? { messageId: openSource.messageId, n: openSource.source.n } : null}
          empty={<HomeIntro />}
          emptyBelow={(attached, tools) => <HomeBelow attached={attached} tools={tools} />}
          className="chat__conversation"
        />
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

      <Confirm
        open={confirmDelete}
        title="Delete this conversation?"
        body={<p className="dialog__text">The messages will be deleted. Documents and saved notes stay.</p>}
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
            clearDraft(conversation.id);
            void refreshConversations();
            navigate("/", { replace: true, state: { fresh: Date.now() } });
          } catch (error) { notify(errorText(error), "error"); }
        }}
      />
    </div>
  );
}
