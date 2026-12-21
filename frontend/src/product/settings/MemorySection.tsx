import { useCallback, useEffect, useState, type KeyboardEvent } from "react";
import { api } from "../api/client";
import type { MemoryEntry } from "../api/types";
import { useAppData } from "../AppData";
import { errorText } from "../format";
import { Confirm } from "../ui/Dialog";
import { download } from "../ui/download";
import { Icon } from "../ui/Icon";

/** What the user asked to have remembered: off until switched on, and every entry theirs to change. */
export function MemorySection({ enabled, onEnabled }: { enabled: boolean; onEnabled: (value: boolean) => void }) {
  const { notify } = useAppData();
  const [items, setItems] = useState<MemoryEntry[] | null>(null);
  const [adding, setAdding] = useState("");
  const [clearing, setClearing] = useState(false);
  const load = useCallback(async () => {
    try { setItems((await api.memory()).items); } catch (error) { notify(errorText(error), "error"); setItems([]); }
  }, [notify]);
  useEffect(() => { void load(); }, [load]);
  const run = async (action: () => Promise<unknown>) => {
    try { await action(); await load(); return true; } catch (error) { notify(errorText(error), "error"); return false; }
  };
  const add = async () => {
    if (adding.trim() && await run(() => api.addMemory(adding, "typed"))) setAdding("");
  };

  return (
    <section className="settings-section" id="settings-memory" aria-labelledby="memory-heading">
      <h2 id="memory-heading">Memory</h2>
      <div className="setting">
        <div className="setting__text">
          <label className="setting__label" htmlFor="memory-on">Use memory</label>
          <span className="setting__help">Only local general chat uses these entries. Earlier answers can still appear in chat history sent to a cloud provider.</span>
        </div>
        <div className="setting__control">
          <label className="switch"><input id="memory-on" type="checkbox" role="switch" checked={enabled} onChange={(event) => onEnabled(event.target.checked)} /><span aria-hidden="true" /></label>
        </div>
      </div>
      {enabled || items?.length ? (
        <>
          <form className="memory__add" onSubmit={(event) => { event.preventDefault(); void add(); }}>
            <label className="visually-hidden" htmlFor="memory-new">Add something to remember</label>
            <input id="memory-new" value={adding} maxLength={400} placeholder="Something to remember" onChange={(event) => setAdding(event.target.value)} />
            <button type="submit" className="button" disabled={!adding.trim()}>Add</button>
          </form>
          <ul className={enabled ? "memory__list" : "memory__list memory__list--off"} aria-label="Saved memories">
            {(items ?? []).map((item) => <MemoryRow key={item.id} item={item}
              onSave={(changes) => run(() => api.updateMemory(item.id, changes))} onDelete={() => void run(() => api.deleteMemory(item.id))} />)}
          </ul>
          {items?.length ? (
            <div className="memory__actions">
              <button type="button" className="link-button" onClick={() => download(api.memoryExportUrl())}><Icon name="download" size={14} />MEMORY.md</button>
              <button type="button" className="link-button" onClick={() => setClearing(true)}><Icon name="trash" size={14} />Delete all</button>
            </div>
          ) : null}
        </>
      ) : null}
      <Confirm open={clearing} title="Delete every memory?" danger confirmLabel="Delete all"
        body={<p className="dialog__text">Saved memories are deleted. Conversations and notes stay.</p>}
        onCancel={() => setClearing(false)} onConfirm={() => { setClearing(false); void run(() => api.clearMemory()); }} />
    </section>
  );
}

function MemoryRow({ item, onSave, onDelete }: { item: MemoryEntry; onSave: (changes: { text?: string; enabled?: boolean }) => Promise<boolean>; onDelete: () => void }) {
  const [text, setText] = useState(item.text);
  useEffect(() => { setText(item.text); }, [item.text]);
  const commit = async () => {
    const next = text.trim();
    if (!next || next === item.text) { setText(item.text); return; }
    if (!(await onSave({ text: next }))) setText(item.text);
  };
  const onKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") event.currentTarget.blur();
    if (event.key === "Escape") { setText(item.text); }
  };
  return (
    <li className={item.enabled ? "memory__item" : "memory__item memory__item--off"}>
      <input type="checkbox" checked={item.enabled} aria-label={`Use: ${item.text}`} onChange={(event) => void onSave({ enabled: event.target.checked })} />
      <input className="memory__text" value={text} maxLength={400} aria-label="Memory text" onChange={(event) => setText(event.target.value)}
        onBlur={() => void commit()} onKeyDown={onKey} />
      <button type="button" className="icon-button icon-button--small" onClick={onDelete} aria-label={`Delete memory: ${item.text}`} data-tip="Delete">
        <Icon name="trash" size={14} /></button>
    </li>
  );
}
