import { useMemo } from "react";
import { NavLink, useMatch, useNavigate } from "react-router-dom";
import { useAppData } from "./AppData";
import { conversationGroup } from "./format";
import { Icon } from "./ui/Icon";
import { isAnswering, useLiveAnswers } from "./chat/streams";

export function Sidebar({ onNavigate }: { onNavigate: () => void }) {
  const { conversations, conversationsLoaded, documents, status } = useAppData();
  const conversationId = useMatch("/c/:conversationId")?.params.conversationId;
  const navigate = useNavigate();
  useLiveAnswers();

  const groups = useMemo(() => {
    const result: Array<{ label: string; items: typeof conversations }> = [];
    for (const conversation of conversations) {
      const label = conversationGroup(conversation.updated_at);
      const last = result[result.length - 1];
      if (last && last.label === label) last.items.push(conversation);
      else result.push({ label, items: [conversation] });
    }
    return result;
  }, [conversations]);
  const processing = documents.filter((doc) => doc.status === "queued" || doc.status === "processing").length;
  const ollamaDown = status !== null && !status.ollama.reachable;

  return (
    <nav className="sidebar" aria-label="Main">
      <div className="sidebar__top">
        <span className="brand" aria-label="RAG-PDF"><span className="brand__mark" aria-hidden="true">R</span>RAG-PDF</span>
        <button type="button" className="button button--new" onClick={() => { navigate("/"); onNavigate(); }}>
          <Icon name="plus" size={16} />New chat
        </button>
      </div>

      <div className="sidebar__conversations">
        {conversationsLoaded && !conversations.length ? <p className="sidebar__empty">Your conversations will appear here.</p> : null}
        {groups.map((group) => (
          <section key={group.label} className="sidebar__group" aria-label={group.label}>
            <h2 className="sidebar__label">{group.label}</h2>
            <ul>
              {group.items.map((conversation) => (
                <li key={conversation.id}>
                  <NavLink
                    to={`/c/${conversation.id}`}
                    onClick={onNavigate}
                    className={conversation.id === conversationId ? "conversation-link conversation-link--active" : "conversation-link"}
                    aria-current={conversation.id === conversationId ? "page" : undefined}
                  >
                    <span className="conversation-link__title">{conversation.title}</span>
                    {isAnswering(conversation.id) ? <span className="spinner spinner--small" aria-label="Answering" />
                      : conversation.document_count ? <span className="conversation-link__docs" title={`${conversation.document_count} attached`}><Icon name="file" size={13} />{conversation.document_count}</span> : null}
                  </NavLink>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      <div className="sidebar__bottom">
        <NavLink to="/library" onClick={onNavigate} className={({ isActive }) => isActive ? "nav-link nav-link--active" : "nav-link"}>
          <Icon name="library" />Library
          <span className="nav-link__meta">{processing ? <><span className="spinner spinner--small" aria-hidden="true" />{processing}</> : documents.length || ""}</span>
        </NavLink>
        <NavLink to="/settings" onClick={onNavigate} className={({ isActive }) => isActive ? "nav-link nav-link--active" : "nav-link"}>
          <Icon name="settings" />Settings
          {ollamaDown ? <span className="nav-link__alert" title="Ollama is not running"><Icon name="alert" size={14} /></span> : null}
        </NavLink>
      </div>
    </nav>
  );
}
