import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { NavLink, useMatch, useNavigate } from "react-router-dom";
import { api } from "./api/client";
import type { ConversationSummary } from "./api/types";
import { useAppData } from "./AppData";
import { clearDraft } from "./chat/drafts";
import { clearAnswer, isAnswering, stopAnswer, useLiveAnswers } from "./chat/streams";
import { conversationGroup, errorText } from "./format";
import { openPalette } from "./search/palette";
import { AnimatedTitle } from "./ui/AnimatedTitle";
import { Confirm } from "./ui/Dialog";
import { download } from "./ui/download";
import { Icon, type IconName } from "./ui/Icon";
import { disconnect, hosted } from "./engine";
import { Brand } from "./ui/Logo";
import { Menu } from "./ui/Menu";

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
export const SHORTCUT = isMac ? "⌘K" : "Ctrl K";

function NavItem({ to, icon, label, meta, onNavigate, collapsed }: {
  to: string; icon: IconName; label: string; meta?: ReactNode; onNavigate: () => void; collapsed: boolean;
}) {
  return (
    <NavLink to={to} onClick={onNavigate} className={({ isActive }) => isActive ? "nav-link nav-link--active" : "nav-link"}
      data-tip={collapsed ? label : undefined} data-tip-side="right" aria-label={collapsed ? label : undefined}>
      <Icon name={icon} size={18} />
      <span className="nav-link__label">{label}</span>
      {meta ? <span className="nav-link__meta">{meta}</span> : null}
    </NavLink>
  );
}

export function Sidebar({ onNavigate, collapsed, onToggle }: { onNavigate: () => void; collapsed: boolean; onToggle: () => void }) {
  const { conversations, conversationsLoaded, documents, status, studyDue, refreshConversations, notify, jobs } = useAppData();
  const conversationId = useMatch("/c/:conversationId")?.params.conversationId;
  const navigate = useNavigate();
  const [filter, setFilter] = useState("");
  const [renaming, setRenaming] = useState<{ id: string; title: string } | null>(null);
  const [removing, setRemoving] = useState<ConversationSummary | null>(null);
  const live = useLiveAnswers();

  const groups = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const result: Array<{ label: string; items: ConversationSummary[] }> = [];
    for (const conversation of conversations) {
      if (needle && !conversation.title.toLowerCase().includes(needle)) continue;
      const label = conversationGroup(conversation.updated_at);
      const last = result[result.length - 1];
      if (last && last.label === label) last.items.push(conversation);
      else result.push({ label, items: [conversation] });
    }
    return result;
  }, [conversations, filter]);
  const processing = documents.filter((doc) => doc.status === "queued" || doc.status === "processing").length;
  const answering = [...live.values()].some((item) => ["sending", "thinking", "writing"].includes(item.phase));
  const ollamaDown = status !== null && !status.generation?.model && !status.ollama.reachable;
  const model = status?.chat_model.name?.replace(/:latest$/, "") ?? null;
  const modelState = status === null ? "unknown" : ollamaDown ? "down" : model ? "ok" : "missing";

  const saveTitle = async () => {
    if (!renaming) return;
    const { id, title } = renaming;
    setRenaming(null);
    const current = conversations.find((item) => item.id === id);
    if (!title.trim() || title.trim() === current?.title) return;
    try {
      await api.renameConversation(id, title.trim());
      void refreshConversations();
    } catch (error) { notify(errorText(error), "error"); }
  };

  const nameAutomatically = async (id: string) => {
    try {
      await api.nameConversation(id);
      void refreshConversations();
    } catch (error) { notify(errorText(error), "error"); }
  };

  return (
    <nav className="sidebar" aria-label="Main">
      <div className="sidebar__top">
        <NavLink to="/" state={{ fresh: Date.now() }} onClick={onNavigate} className="sidebar__home"
          aria-label={answering ? "RAG-PDF, answering" : processing ? "RAG-PDF, preparing documents" : "RAG-PDF"}>
          <Brand busy={answering || processing > 0} compact={collapsed} />
        </NavLink>
        <button type="button" className="icon-button sidebar__collapse" onClick={onToggle}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} data-tip={`${collapsed ? "Expand" : "Collapse"} (${isMac ? "⌘" : "Ctrl"} \\)`}
          data-tip-side={collapsed ? "right" : undefined} aria-expanded={!collapsed}>
          <Icon name="sidebar" size={18} />
        </button>
      </div>

      <div className="sidebar__actions">
        <button type="button" className="new-chat" onClick={() => { navigate("/", { state: { fresh: Date.now() } }); onNavigate(); }}
          data-tip={collapsed ? "New chat" : undefined} data-tip-side="right" aria-label="New chat">
          <Icon name="plus" size={17} /><span className="new-chat__label">New chat</span>
        </button>
        <button type="button" className="sidebar__search" onClick={() => { openPalette(); onNavigate(); }} aria-label="Search everything"
          data-tip={collapsed ? `Search (${SHORTCUT})` : undefined} data-tip-side="right">
          <Icon name="search" size={16} /><span className="sidebar__search-label">Search</span><kbd>{SHORTCUT}</kbd>
        </button>
      </div>

      <div className="sidebar__nav">
        <NavItem to="/library" icon="library" label="Library" onNavigate={onNavigate} collapsed={collapsed}
          meta={processing ? <><span className="spinner spinner--small" aria-hidden="true" />{processing}</> : documents.length || null} />
        <NavItem to="/notebook" icon="note" label="Notebook" onNavigate={onNavigate} collapsed={collapsed} />
        <NavItem to="/study" icon="cards" label="Study" onNavigate={onNavigate} collapsed={collapsed}
          meta={studyDue ? <span className="nav-link__due" aria-label={`${studyDue} ${studyDue === 1 ? "card" : "cards"} due`}>{studyDue}</span> : null} />
        <NavItem to="/compare" icon="table" label="Compare" onNavigate={onNavigate} collapsed={collapsed}
          meta={jobs.length ? <span className="nav-link__working" role="status" aria-label={jobs.length === 1 ? "A table is being filled" : `${jobs.length} tables are being filled`}>
            <span className="spinner spinner--small" aria-hidden="true" /></span> : null} />
      </div>

      <div className="sidebar__conversations" hidden={collapsed}>
        <div className="sidebar__section-head">
          <h2 className="sidebar__label">Chats</h2>
          {conversations.length > 5 ? (
            <label className="sidebar__filter">
              <Icon name="search" size={13} />
              <span className="visually-hidden">Filter chats</span>
              <input type="search" value={filter} placeholder="Filter" onChange={(event) => setFilter(event.target.value)}
                onKeyDown={(event) => { if (event.key === "Escape") setFilter(""); }} />
            </label>
          ) : null}
        </div>
        {conversationsLoaded && !conversations.length ? <p className="sidebar__empty">Your conversations appear here.</p> : null}
        {conversations.length && !groups.length ? (
          <p className="sidebar__empty">No titles match. <button type="button" className="link-button" onClick={() => { openPalette(filter); setFilter(""); }}>Search inside chats</button></p>
        ) : null}
        {groups.map((group) => (
          <section key={group.label} className="sidebar__group" aria-label={group.label}>
            <h3 className="sidebar__group-label">{group.label}</h3>
            <ul>
              {group.items.map((conversation) => (
                <ConversationRow key={conversation.id} conversation={conversation} active={conversation.id === conversationId}
                  answering={isAnswering(conversation.id)} onNavigate={onNavigate}
                  renaming={renaming?.id === conversation.id ? renaming.title : null}
                  onRenameChange={(title) => setRenaming({ id: conversation.id, title })}
                  onRenameDone={(save) => { if (save) void saveTitle(); else setRenaming(null); }}
                  menu={[
                    { label: "Rename", icon: "pencil", onSelect: () => setRenaming({ id: conversation.id, title: conversation.title }) },
                    { label: "Name automatically", icon: "bulb", onSelect: () => void nameAutomatically(conversation.id) },
                    { label: "Export as Markdown", icon: "download", onSelect: () => download(api.exportConversationUrl(conversation.id)) },
                    { label: "Delete", icon: "trash", danger: true, divider: true, onSelect: () => setRemoving(conversation) },
                  ]} />
              ))}
            </ul>
          </section>
        ))}
      </div>

      <div className="sidebar__bottom">
        {hosted && <button className="model-status" type="button" onClick={() => void disconnect()}
          aria-label="Disconnect local engine" title="Disconnect local engine">
          <Icon name="close" size={18} />
          {!collapsed && <span className="model-status__text">Local engine · Disconnect</span>}
        </button>}
        <NavLink to="/settings" onClick={onNavigate} className={({ isActive }) => `model-status model-status--${modelState}${isActive ? " model-status--active" : ""}`}
          data-tip={collapsed ? "Settings" : undefined} data-tip-side="right"
          aria-label={`Settings. ${modelState === "down" ? "Ollama is not running" : modelState === "missing" ? "No chat model" : model ? `Answers use ${model}` : ""}`}>
          <span className="model-status__icon"><Icon name="settings" size={18} /><span className="model-status__dot" aria-hidden="true" /></span>
          <span className="model-status__text">
            <span className="model-status__label">Settings</span>
            {modelState === "down" || modelState === "missing"
              ? <span className="model-status__model">{modelState === "down" ? "Ollama not running" : "No chat model"}</span> : null}
          </span>
        </NavLink>
      </div>

      <Confirm
        open={removing !== null}
        title="Delete this conversation?"
        body={<p className="dialog__text">“{removing?.title}” will be deleted. Documents and saved notes stay.</p>}
        confirmLabel="Delete"
        danger
        onCancel={() => setRemoving(null)}
        onConfirm={async () => {
          const target = removing;
          setRemoving(null);
          if (!target) return;
          stopAnswer(target.id);
          try {
            await api.deleteConversation(target.id);
            clearAnswer(target.id);
            clearDraft(target.id);
            void refreshConversations();
            if (target.id === conversationId) navigate("/", { replace: true, state: { fresh: Date.now() } });
          } catch (error) { notify(errorText(error), "error"); }
        }}
      />
    </nav>
  );
}

function ConversationRow({ conversation, active, answering, onNavigate, renaming, onRenameChange, onRenameDone, menu }: {
  conversation: ConversationSummary; active: boolean; answering: boolean; onNavigate: () => void;
  renaming: string | null; onRenameChange: (title: string) => void; onRenameDone: (save: boolean) => void;
  menu: Parameters<typeof Menu>[0]["items"];
}) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (renaming !== null) { input.current?.focus(); input.current?.select(); } }, [renaming !== null]); // eslint-disable-line react-hooks/exhaustive-deps
  if (renaming !== null) {
    return (
      <li className="conversation-row conversation-row--editing">
        <input ref={input} className="conversation-row__input" value={renaming} maxLength={120} aria-label="Conversation title"
          onChange={(event) => onRenameChange(event.target.value)} onBlur={() => onRenameDone(true)}
          onKeyDown={(event) => {
            if (event.key === "Enter") { event.preventDefault(); onRenameDone(true); }
            if (event.key === "Escape") { event.preventDefault(); onRenameDone(false); }
          }} />
      </li>
    );
  }
  return (
    <li className={`conversation-row${active ? " conversation-row--active" : ""}`}>
      <NavLink to={`/c/${conversation.id}`} onClick={onNavigate} className="conversation-row__link" aria-current={active ? "page" : undefined}
        onDoubleClick={(event) => { event.preventDefault(); onRenameChange(conversation.title); }}>
        <AnimatedTitle text={conversation.title} className="conversation-row__title" />
        {answering ? <span className="writing-dots" aria-label="Answering"><i /><i /><i /></span>
          : conversation.document_count ? (
            <span className="conversation-row__docs" aria-label={`${conversation.document_count} ${conversation.document_count === 1 ? "document" : "documents"} attached`}>
              <Icon name="file" size={12} />{conversation.document_count > 1 ? conversation.document_count : null}
            </span>
          ) : null}
      </NavLink>
      <Menu label={`Options for ${conversation.title}`} triggerClassName="icon-button icon-button--small conversation-row__menu" items={menu} />
    </li>
  );
}
