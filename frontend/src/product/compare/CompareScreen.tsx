import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import { startAnswer } from "../chat/streams";
import type { CellReason, Comparison, ComparisonCell, ComparisonSummary, LibraryDocument } from "../api/types";
import { useAppData } from "../AppData";
import { documentState, errorText, formatDate } from "../format";
import { Cover } from "../ui/Cover";
import { Confirm, Dialog } from "../ui/Dialog";
import { download } from "../ui/download";
import { markEvidence } from "../ui/evidence";
import { Header } from "../ui/Header";
import { Icon, type IconName } from "../ui/Icon";
import { Menu } from "../ui/Menu";

const SUGGESTED = ["Main topic", "Publication date", "Authors", "Key findings", "Methods", "Limitations", "Recommendations", "Dates mentioned"];
const MAX_FIELDS = 12;
const MAX_DOCUMENTS = 10;

/* ------------------------------------------------------------ cell states */

type CellKind = "found" | "check" | "unsupported" | "edited" | "missing" | "failed" | "pending" | "empty";
const KINDS: Record<Exclude<CellKind, "pending" | "empty">, { label: string; icon: IconName; explain: string }> = {
  found: { label: "Extracted", icon: "file", explain: "Extracted from the cited passage. Review the source before relying on the value." },
  check: { label: "Needs review", icon: "alert", explain: "Review the cited passage before relying on this value." },
  unsupported: { label: "Unsupported", icon: "close", explain: "The model gave this value, but no passage it was shown supports it." },
  edited: { label: "Edited", icon: "pencil", explain: "You entered this value." },
  missing: { label: "Not found", icon: "search", explain: "No passage that was read states it. That does not prove the document leaves it out." },
  failed: { label: "Not checked", icon: "alert", explain: "This cell could not be filled." },
};
const FAILURES: Partial<Record<CellReason, string>> = {
  not_searchable: "The document can't be searched yet.",
  removed: "The document was removed from the library.",
  model_error: "The model failed on this cell. Fill again to retry.",
  unreadable_reply: "The model's reply could not be read. Fill again to retry.",
};

const DOUBTS: Partial<Record<CellReason, string>> = {
  legacy_review: "An earlier version extracted this value. Review the cited passage for the subject and field.",
  number_mismatch: "A number in this value is not printed in the passage.",
  not_a_date: "This field asks for a date, and the value is not one.",
  not_a_quantity: "This field asks for a quantity, and the value has none.",
  title_only: "This only repeats the document's own name, which every passage supports.",
  only_planned: "The passage presents this as a plan or an expectation. It may not be what happened.",
  several_values: "Several figures are run together, and this fact asks for one. Read the passage and choose.",
  relation_unconfirmed: "The wording is in the passage, but it could not be confirmed that it states this fact about this document.",
  file_details: "Recorded in the PDF file's details, not printed on a page. It can be whoever exported the file.",
};

const partly = (cell: ComparisonCell) => Boolean(cell.searched && cell.total && cell.searched < cell.total);

/** What a cell's state means, as specifically as is known. */
export function explainCell(cell: ComparisonCell, kind: CellKind): string {
  if (cell.alternatives?.length) return "The document states more than one value. Read each passage before choosing.";
  if (cell.reason && DOUBTS[cell.reason]) return DOUBTS[cell.reason] as string;
  if (kind === "missing") {
    if (cell.reason === "pictures") return "Compare reads text, not pictures, so this cannot be answered here. Open the document to look.";
    if (partly(cell)) return `Not in the ${cell.searched} of ${cell.total} passages read. It may be elsewhere: search the whole document.`;
    if (cell.searched && cell.total) return `All ${cell.total} passages of the document's text were read and none was found to state it. Text in pictures is not read.`;
  }
  return kind === "failed" ? (cell.reason && FAILURES[cell.reason]) || cell.value || KINDS.failed.explain
    : kind === "empty" || kind === "pending" ? "Not filled yet." : KINDS[kind].explain;
}

export function cellKind(cell: ComparisonCell | undefined): CellKind {
  if (!cell) return "empty";
  if (cell.status === "failed") return "failed";
  if (cell.status === "not_found") return cell.reason === "manual" ? "edited" : "missing";
  if (cell.reason === "manual") return "edited";
  if (cell.reason === "unsupported") return "unsupported";
  if (cell.alternatives?.length) return "check";
  return cell.reason === "extracted" ? "found" : "check";
}

/* ------------------------------------------------------------ list */

/** Tables that extract the same facts from several documents. */
export function CompareScreen() {
  const location = useLocation();
  const navigate = useNavigate();
  const [tables, setTables] = useState<ComparisonSummary[] | null>(null);
  const { documents } = useAppData();
  const seed = (location.state as { fromDocument?: string } | null)?.fromDocument;
  useEffect(() => {
    if (seed) { navigate("/compare/new", { replace: true, state: { fromDocument: seed } }); return; }
    api.comparisons().then(setTables).catch(() => setTables([]));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const byId = new Map(documents.map((doc) => [doc.id, doc]));

  if (tables && !tables.length) return <TableDraft />;
  return (
    <div className="screen compare">
      <Header title="Compare" meta={tables ? `${tables.length} ${tables.length === 1 ? "table" : "tables"}` : null}
        actions={<button type="button" className="button button--primary" onClick={() => navigate("/compare/new")}><Icon name="plus" size={15} />New table</button>} />
      <div className="screen__body">
        <div className="screen__inner" style={{ "--content": "980px" } as React.CSSProperties}>
          {tables === null ? <p className="muted-state" role="status"><span className="spinner" aria-hidden="true" />Loading…</p> : null}
          <ul className="table-list">
            {(tables ?? []).map((table, index) => {
              const docs = table.document_ids.map((id) => byId.get(id)).filter((doc): doc is LibraryDocument => doc !== undefined);
              return (
                <li key={table.id} style={{ animationDelay: `${index * 35}ms` }}>
                  <Link to={`/compare/${table.id}`} className="table-row">
                    <span className="table-row__glyph" aria-hidden="true" style={{ "--cols": Math.min(4, table.document_ids.length), "--rows": Math.min(4, table.fields.length) } as React.CSSProperties}>
                      {Array.from({ length: Math.min(4, table.fields.length) * Math.min(4, table.document_ids.length) }, (_, cell) => <i key={cell} />)}
                    </span>
                    <span className="table-row__body">
                      <span className="table-row__title">{table.title}</span>
                      <span className="table-row__fields">{table.fields.join(" · ")}</span>
                    </span>
                    <span className="table-row__docs">
                      <span className="cover-stack" aria-hidden="true">{docs.slice(0, 4).map((doc) => <Cover key={doc.id} document={doc} size="tiny" />)}</span>
                      <span>{table.document_ids.length} {table.document_ids.length === 1 ? "document" : "documents"}</span>
                    </span>
                    <span className="table-row__date">{formatDate(table.updated_at)}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------ draft */

/** A new table, built where it will be filled: documents become columns, facts become rows. */
export function TableDraft() {
  const location = useLocation();
  const navigate = useNavigate();
  const { documents, notify, status } = useAppData();
  const seed = (location.state as { fromDocument?: string } | null)?.fromDocument;
  const [chosen, setChosen] = useState<string[]>(seed ? [seed] : []);
  const [fields, setFields] = useState<string[]>([]);
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const ready = documents.filter((doc) => documentState(doc).tone === "ready");
  const byId = new Map(documents.map((doc) => [doc.id, doc]));
  const columns = chosen.map((id) => byId.get(id)).filter((doc): doc is LibraryDocument => doc !== undefined);
  const canRun = Boolean(status?.chat_model.name);
  const toggle = (id: string) => setChosen((current) => current.includes(id) ? current.filter((value) => value !== id)
    : current.length >= MAX_DOCUMENTS ? current : [...current, id]);

  const create = async () => {
    setBusy(true);
    try {
      const table = await api.createComparison({ document_ids: chosen, fields, ...(title.trim() ? { title: title.trim() } : {}) });
      navigate(`/compare/${table.id}`, { replace: true, state: { run: true } });
    } catch (error) { notify(errorText(error), "error"); setBusy(false); }
  };

  return (
    <div className="screen compare">
      <Header title={<input className="draft__title" value={title} maxLength={120} placeholder="New table" aria-label="Table title"
        onChange={(event) => setTitle(event.target.value)} />}
        back={location.pathname === "/compare/new" ? <button type="button" className="icon-button" aria-label="Back to Compare" onClick={() => navigate("/compare")}><Icon name="left" /></button> : undefined}
        meta={fields.length && chosen.length ? `${fields.length} × ${chosen.length}` : null}
        actions={<button type="button" className="button button--primary" disabled={!chosen.length || columns.length !== chosen.length || !fields.length || busy || !canRun}
          data-tip={!canRun ? "Needs a chat model in Ollama" : undefined} onClick={() => void create()}>
          <Icon name="play" size={14} />{fields.length && chosen.length ? `Fill ${fields.length * chosen.length} ${fields.length * chosen.length === 1 ? "cell" : "cells"}` : "Fill table"}
        </button>} />
      <div className="screen__body">
        <div className="draft">
          {!documents.length ? (
            <p className="draft__empty">Comparing needs documents. <Link to="/library">Add PDFs to the library</Link>.</p>
          ) : (
            <section className="draft__docs" aria-labelledby="draft-docs">
              <h2 id="draft-docs" className="section-label">Documents <span>{chosen.length === 1 ? "Select another to compare" : chosen.length ? `${chosen.length} of up to ${MAX_DOCUMENTS}` : "choose two or more"}</span></h2>
              <ul className="draft__shelf">
                {documents.map((doc) => {
                  const on = chosen.includes(doc.id);
                  const usable = ready.includes(doc);
                  return (
                    <li key={doc.id}>
                      <button type="button" className={on ? "scope-doc scope-doc--on" : "scope-doc"} aria-pressed={on} disabled={!on && (!usable || chosen.length >= MAX_DOCUMENTS)}
                        onClick={() => toggle(doc.id)} data-tip={usable ? undefined : documentState(doc).label}>
                        <span className="scope-doc__cover"><Cover document={doc} size="small" />{on ? <span className="scope-doc__tick"><Icon name="check" size={12} /></span> : null}</span>
                        <span className="scope-doc__title">{doc.title}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </section>
          )}
          <div className="grid-wrap">
            <table className="grid-table grid-table--draft">
              <thead>
                <tr>
                  <th scope="col" className="grid-table__corner">Fact</th>
                  {columns.map((doc) => <th key={doc.id} scope="col" className="grid-col"><DocHead doc={doc} onRemove={() => toggle(doc.id)} /></th>)}
                  {!columns.length ? <th scope="col" className="grid-col grid-col--placeholder">Choose documents above</th> : null}
                </tr>
              </thead>
              <tbody>
                {fields.map((field) => (
                  <tr key={field} className="grid-row--new">
                    <th scope="row" className="grid-field">
                      <span className="grid-field__name">{field}</span>
                      <button type="button" className="icon-button icon-button--small grid-field__remove" aria-label={`Remove ${field}`}
                        onClick={() => setFields((current) => current.filter((item) => item !== field))}><Icon name="close" size={13} /></button>
                    </th>
                    {columns.map((doc) => <td key={doc.id} className="grid-cell grid-cell--empty"><span className="grid-cell__blank" /></td>)}
                    {!columns.length ? <td className="grid-cell grid-cell--empty" /> : null}
                  </tr>
                ))}
                <tr>
                  <th scope="row" className="grid-field grid-field--add" colSpan={Math.max(1, columns.length) + 1}>
                    <FactInput fields={fields} onAdd={(value) => setFields((current) => [...current, value])} autoFocus={chosen.length > 0} />
                  </th>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}

type TableDocument = LibraryDocument | { id: string; title: string; status: "missing" };

function DocHead({ doc, onRemove }: { doc: TableDocument; onRemove?: () => void }) {
  const missing = doc.status === "missing";
  return (
    <span className="doc-head">
      {"page_count" in doc ? <Cover document={doc} size="tiny" /> : <span className="doc-head__gone"><Icon name="file" size={13} /></span>}
      {missing ? <span className="doc-head__title doc-head__title--gone">{doc.title}</span>
        : <Link className="doc-head__title" to={`/documents/${doc.id}`}>{doc.title}</Link>}
      {onRemove ? <button type="button" className="icon-button icon-button--small doc-head__remove" aria-label={`Remove ${doc.title}`} onClick={onRemove}><Icon name="close" size={12} /></button> : null}
    </span>
  );
}

/** Type a fact and press Enter, or pick a suggestion. */
function FactInput({ fields, onAdd, autoFocus = false }: { fields: string[]; onAdd: (value: string) => void; autoFocus?: boolean }) {
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (autoFocus) input.current?.focus({ preventScroll: true }); }, [autoFocus]);
  const full = fields.length >= MAX_FIELDS;
  const add = (value: string) => {
    const clean = value.trim().replace(/\s+/g, " ").slice(0, 80);
    if (clean && !fields.some((field) => field.toLowerCase() === clean.toLowerCase()) && !full) onAdd(clean);
    setText("");
    input.current?.focus();
  };
  const onKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter" || event.key === ",") { event.preventDefault(); add(text); }
  };
  const suggestions = SUGGESTED.filter((item) => !fields.some((field) => field.toLowerCase() === item.toLowerCase())).slice(0, 5);
  return (
    <div className="fact-input">
      <label className="fact-input__field">
        <Icon name="plus" size={14} />
        <span className="visually-hidden">Add a fact to find</span>
        <input ref={input} value={text} disabled={full} onChange={(event) => setText(event.target.value)} onKeyDown={onKey}
          placeholder={full ? `Up to ${MAX_FIELDS} facts` : fields.length ? "Add another fact" : "Add a fact to find, such as Launch date"} maxLength={80} />
        {text.trim() ? <kbd>Enter</kbd> : null}
      </label>
      {!full && suggestions.length ? (
        <span className="fact-input__suggest">
          {suggestions.map((item) => <button key={item} type="button" className="chip chip--ghost" onClick={() => add(item)}>{item}</button>)}
        </span>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------ a table */

export function ComparisonScreen() {
  const { comparisonId = "" } = useParams<{ comparisonId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const { documents, notify, status, refreshJobs } = useAppData();
  const [table, setTable] = useState<Comparison | null>(null);
  const [starting, setStarting] = useState(false);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<{ documentId: string; field: string } | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  // A cell the reader edited, whose value a new look-up would replace: asked about first.
  const [replacing, setReplacing] = useState<{ document_id: string; field: string } | null>(null);
  const known = useRef<Set<string> | null>(null);
  const autoRun = useRef((location.state as { run?: boolean } | null)?.run === true);

  // Cells that appear while the page is watching are marked as new.
  const show = useCallback((next: Comparison) => {
    const stamps = new Set(next.cells.map((cell) => `${cell.document_id}|${cell.field}|${cell.status}|${cell.value}`));
    if (known.current) {
      const added = [...stamps].filter((stamp) => !known.current?.has(stamp)).map((stamp) => stamp.split("|").slice(0, 2).join("|"));
      if (added.length) setFresh((current) => new Set([...current, ...added]));
    }
    known.current = stamps;
    setTable(next);
  }, []);
  const load = useCallback(async () => {
    try { show(await api.comparison(comparisonId)); } catch (error) { notify(errorText(error), "error"); navigate("/compare", { replace: true }); }
  }, [comparisonId, navigate, notify, show]);
  useEffect(() => { known.current = null; void load(); }, [load]);
  const job = table?.job ?? null;
  const active = job?.status === "queued" || job?.status === "running";
  // The table is filled by the server; this page only watches, and stops watching when it is left.
  useEffect(() => {
    if (!active) return undefined;
    let stopped = false;
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      api.comparison(comparisonId).then((next) => { if (!stopped) { show(next); if (next.job?.status !== "queued" && next.job?.status !== "running") void refreshJobs(); } })
        .catch(() => undefined);
    }, 1200);
    return () => { stopped = true; window.clearInterval(timer); };
  }, [active, comparisonId, refreshJobs, show]);

  const cells = useMemo(() => new Map((table?.cells ?? []).map((cell) => [`${cell.document_id}|${cell.field}`, cell])), [table]);
  const total = table ? table.fields.length * table.documents.length : 0;
  const missing = table ? total - table.cells.filter((cell) => cell.status !== "failed").length : 0;
  const canRun = Boolean(status?.chat_model.name);

  const run = useCallback(async (options: { refresh?: boolean; cell?: { document_id: string; field: string }; thorough?: boolean;
    replace_edited?: boolean } = {}) => {
    if (!table) return;
    setStarting(true);
    try {
      const started = await api.startComparison(table.id, options);
      setTable((current) => current && { ...current, job: started });
      await refreshJobs();
      // A job with little to do can finish before the first look.
      await load();
    } catch (failure) { notify(errorText(failure), "error"); }
    finally { setStarting(false); }
  }, [table, notify, refreshJobs, load]);
  const cancel = async () => {
    try { await api.cancelComparison(comparisonId); await load(); await refreshJobs(); }
    catch (failure) { notify(errorText(failure), "error"); }
  };
  const waiting = useMemo(() => new Set(active ? (job?.remaining ?? []).map((item) => `${item.document_id}|${item.field}`) : []), [active, job]);
  const reading = active && job?.current ? `${job.current.document_id}|${job.current.field}` : null;
  const failedCells = table?.cells.filter((cell) => cell.status === "failed").length ?? 0;

  useEffect(() => {
    if (autoRun.current && table && canRun) { autoRun.current = false; navigate(".", { replace: true, state: null }); void run(); }
  }, [table, canRun, run, navigate]);

  const save = async (changes: { title?: string; fields?: string[]; document_ids?: string[] }) => {
    if (!table) return null;
    try { const next = await api.updateComparison(table.id, changes); setTable(next); return next; } catch (error) { notify(errorText(error), "error"); return null; }
  };

  if (!table) return <div className="screen"><p className="muted-state" role="status" style={{ padding: 28 }}><span className="spinner" aria-hidden="true" />Loading…</p></div>;
  const counts = new Map<CellKind, number>();
  for (const cell of table.cells) counts.set(cellKind(cell), (counts.get(cellKind(cell)) ?? 0) + 1);
  const openCell = open ? cells.get(`${open.documentId}|${open.field}`) : undefined;
  const openDoc = open ? table.documents.find((doc) => doc.id === open.documentId) : undefined;
  const found = (counts.get("found") ?? 0) + (counts.get("check") ?? 0) + (counts.get("edited") ?? 0);

  return (
    <div className={open ? "screen compare comparison comparison--inspecting" : "screen compare comparison"}>
      <Header
        back={<button type="button" className="icon-button" aria-label="Back to Compare" onClick={() => navigate("/compare")}><Icon name="left" /></button>}
        title={renaming !== null ? (
          <input className="draft__title" value={renaming} maxLength={120} aria-label="Table title" autoFocus
            onChange={(event) => setRenaming(event.target.value)}
            onBlur={() => { const next = renaming.trim(); setRenaming(null); if (next && next !== table.title) void save({ title: next }); }}
            onKeyDown={(event) => { if (event.key === "Enter") event.currentTarget.blur(); if (event.key === "Escape") setRenaming(null); }} />
        ) : <button type="button" className="chat-head__title" onClick={() => setRenaming(table.title)} data-tip="Rename">{table.title}</button>}
        meta={table.cells.length ? `${found} of ${total} found` : `${table.fields.length} × ${table.documents.length}`}
        actions={<>
          {active ? (
            <button type="button" className="button" onClick={() => void cancel()}><Icon name="stop" size={12} />Cancel</button>
          ) : missing > 0 ? (
            <button type="button" className="button button--primary" disabled={!canRun || starting} onClick={() => void run()}>
              <Icon name="play" size={14} />{!table.cells.length ? "Fill table" : failedCells === missing ? `Retry ${failedCells} failed`
                : job?.status === "cancelled" || job?.status === "interrupted" ? `Resume ${missing} left` : `Fill ${missing} remaining`}</button>
          ) : null}
          <Menu label="Export" triggerClassName="button button--ghost" trigger={<><Icon name="download" size={15} />Export</>} items={[
            { label: "CSV (spreadsheet)", icon: "table", onSelect: () => download(api.exportComparisonUrl(table.id, "csv")) },
            { label: "Markdown", icon: "text", onSelect: () => download(api.exportComparisonUrl(table.id, "md")) },
          ]} />
          <Menu label="Table options" items={[
            { label: "Add or remove documents", icon: "file", onSelect: () => setChoosing(true) },
            { label: "Rename", icon: "pencil", onSelect: () => setRenaming(table.title) },
            { label: "Fill again from scratch", icon: "refresh", disabled: !canRun || active || starting, onSelect: () => {
              const edited = counts.get("edited") ?? 0;
              if (edited) notify(`Your ${edited === 1 ? "edited value is" : `${edited} edited values are`} kept. Look a cell up again to replace it.`);
              void run({ refresh: true });
            } },
            { label: "Delete table", icon: "trash", danger: true, divider: true, onSelect: () => setRemoving(true) },
          ]} />
        </>}
      />
      <div className="comparison__status" role="status" aria-live="polite">
        {active && job ? (
          job.status === "queued" ? <span className="comparison__running">Waiting: another table is being filled first</span>
            : <span className="comparison__running"><span className="reading-lines" aria-hidden="true"><i /><i /><i /></span>
              Filling {job.done} of {job.total}<span className="comparison__elsewhere">continues if you leave this page</span></span>
        ) : job?.status === "cancelled" && missing > 0 ? <span>Cancelled with {missing} {missing === 1 ? "cell" : "cells"} left.</span>
          : job?.status === "interrupted" && missing > 0 ? <span>Stopped when RAG-PDF closed, with {missing} {missing === 1 ? "cell" : "cells"} left.</span>
            : job?.status === "failed" && missing > 0 ? <span className="comparison__failed" role="alert"><Icon name="alert" size={13} />{job.error?.message ?? "Filling stopped."}</span>
              : !table.cells.length ? <span>Not filled yet.</span> : null}
        {table.cells.length ? (
          <ul className="cell-key" aria-label="Cells by state">
            {(["found", "check", "unsupported", "edited", "missing", "failed"] as const).filter((kind) => counts.get(kind)).map((kind) => (
              <li key={kind} className={`cell-key__item cell-key__item--${kind}`} data-tip={KINDS[kind].explain}>
                <span className="cell-key__swatch" aria-hidden="true" />{KINDS[kind].label} <strong>{counts.get(kind)}</strong>
              </li>
            ))}
          </ul>
        ) : null}
        {job?.status === "running" && job.total ? <span className="comparison__bar" aria-hidden="true"><span style={{ transform: `scaleX(${job.done / job.total})` }} /></span> : null}
      </div>
      <div className="comparison__layout">
        <div className="grid-wrap comparison__scroll">
          <table className="grid-table">
            <thead>
              <tr>
                <th scope="col" className="grid-table__corner">Fact</th>
                {table.documents.map((doc) => <th key={doc.id} scope="col" className="grid-col"><DocHead doc={doc} /></th>)}
                <th scope="col" className="grid-col grid-col--add">
                  <button type="button" className="icon-button icon-button--small" aria-label="Add or remove documents" data-tip="Documents" onClick={() => setChoosing(true)}><Icon name="plus" size={15} /></button>
                </th>
              </tr>
            </thead>
            <tbody>
              {table.fields.map((field) => (
                <tr key={field}>
                  <th scope="row" className="grid-field">
                    <span className="grid-field__name">{field}</span>
                    {table.fields.length > 1 ? (
                      <button type="button" className="icon-button icon-button--small grid-field__remove" aria-label={`Remove ${field}`} disabled={active}
                        onClick={() => void save({ fields: table.fields.filter((item) => item !== field) })}><Icon name="close" size={13} /></button>
                    ) : null}
                  </th>
                  {table.documents.map((doc) => {
                    const key = `${doc.id}|${field}`;
                    const cell = cells.get(key);
                    const kind = reading === key ? "pending" : cellKind(cell);
                    const queued = waiting.has(key) && reading !== key && !cell;
                    const selected = open?.documentId === doc.id && open.field === field;
                    return (
                      <td key={doc.id} className={`grid-cell grid-cell--${kind}${fresh.has(key) ? " grid-cell--fresh" : ""}${selected ? " grid-cell--active" : ""}`}>
                        {kind === "pending" ? <span className="grid-cell__reading"><span className="grid-cell__shimmer" aria-hidden="true" />Reading</span>
                          : kind === "empty" ? <span className="grid-cell__blank">{queued ? "Waiting" : "Not filled"}</span>
                            : (
                              <button type="button" className="grid-cell__button" onClick={() => setOpen({ documentId: doc.id, field })}
                                aria-label={`${field} for ${doc.title}: ${cell?.value || KINDS[kind].label}. ${KINDS[kind].label}. Show details.`}>
                                {kind === "missing" || kind === "failed" ? (
                                  <span className="grid-cell__none">{kind === "failed" ? <><Icon name="alert" size={13} />Not checked</>
                                    : cell?.reason === "pictures" ? "Needs the pictures" : "Not found"}
                                    {kind === "missing" && cell && partly(cell) ? <span className="grid-cell__searched">{cell.searched} of {cell.total} passages read</span> : null}</span>
                                ) : <span className="grid-cell__value"><span>{cell?.value}</span></span>}
                                {kind !== "missing" && kind !== "failed" ? (
                                  <span className="grid-cell__tags">
                                    {cell?.page ? <span className="grid-cell__page">p. {cell.page}</span> : null}
                                    {kind !== "found" ? <span className={`grid-cell__tag grid-cell__tag--${kind}`}>
                                      {cell?.alternatives?.length ? `${cell.alternatives.length + 1} values` : cell?.reason === "file_details" ? "File details" : KINDS[kind].label}</span> : null}
                                  </span>
                                ) : null}
                              </button>
                            )}
                      </td>
                    );
                  })}
                  <td className="grid-cell grid-cell--spacer" aria-hidden="true" />
                </tr>
              ))}
              <tr>
                <th scope="row" className="grid-field grid-field--add" colSpan={table.documents.length + 2}>
                  <FactInput fields={table.fields} onAdd={(value) => { void save({ fields: [...table.fields, value] }); }} />
                </th>
              </tr>
            </tbody>
          </table>
        </div>
        {open && openDoc ? (
          <CellInspector key={`${open.documentId}|${open.field}`} table={table} field={open.field} doc={openDoc} cell={openCell}
            documents={documents} canRun={canRun && !starting && !waiting.has(`${open.documentId}|${open.field}`)} onClose={() => setOpen(null)}
            onRerun={() => {
              const cell = { document_id: open.documentId, field: open.field };
              if (openCell?.reason === "manual") setReplacing(cell);
              else void run({ cell });
            }}
            onSearchAll={() => void run({ cell: { document_id: open.documentId, field: open.field }, thorough: true })}
            searching={waiting.has(`${open.documentId}|${open.field}`)}
            onSaved={(next) => show(next)} />
        ) : null}
      </div>

      {choosing ? <ChooseDocuments table={table} onClose={() => setChoosing(false)} onSave={async (ids) => { if (await save({ document_ids: ids })) setChoosing(false); }} /> : null}
      <Confirm open={replacing !== null} title="Replace your value?" confirmLabel="Replace"
        body={<p className="dialog__text">You edited this cell. Looking it up again replaces your value with what is found in the document.</p>}
        onCancel={() => setReplacing(null)} onConfirm={() => {
          const cell = replacing;
          setReplacing(null);
          if (cell) void run({ cell, replace_edited: true });
        }} />
      <Confirm open={removing} title="Delete this table?" danger confirmLabel="Delete" body={<p className="dialog__text">The table and its values will be deleted. Documents stay.</p>}
        onCancel={() => setRemoving(false)} onConfirm={async () => {
          setRemoving(false);
          try { await api.deleteComparison(table.id); navigate("/compare", { replace: true }); } catch (error) { notify(errorText(error), "error"); }
        }} />
    </div>
  );
}

/** One cell's evidence: what was found, why it has its state, the passage, and the value to correct. */
function CellInspector({ table, field, doc, cell, documents, canRun, onClose, onRerun, onSearchAll, searching, onSaved }: {
  table: Comparison; field: string; doc: Comparison["documents"][number]; cell: ComparisonCell | undefined; documents: LibraryDocument[];
  canRun: boolean; onClose: () => void; onRerun: () => void; onSearchAll: () => void; searching: boolean; onSaved: (table: Comparison) => void;
}) {
  const { notify } = useAppData();
  const kind = cellKind(cell);
  const [value, setValue] = useState(cell?.status === "found" ? cell.value : "");
  const [busy, setBusy] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  useEffect(() => { setValue(cell?.status === "found" ? cell.value : ""); }, [cell?.value, cell?.status]);
  const exists = documents.some((item) => item.id === doc.id);
  const navigate = useNavigate();
  // Facts that exist only in a chart or picture are not filled in from a model's reading of it
  // (measured: it can invent a value). It is asked in chat, where the picture is beside the answer.
  const lookInFigures = async () => {
    try {
      const conversation = await api.createConversation([doc.id]);
      void startAnswer(conversation.id, `Look in the figures, charts and tables of this document: what does it show for “${field}”?`);
      navigate(`/c/${conversation.id}`);
    } catch (error) { notify(errorText(error), "error"); }
  };
  const explain = cell ? explainCell(cell, kind) : "Not filled yet.";
  // Offered where more of the document could change the answer.
  const canSearchMore = Boolean(cell && partly(cell) && cell.reason !== "pictures" && (kind === "missing" || kind === "check" || kind === "unsupported"));
  const changed = value.trim() !== (cell?.status === "found" ? cell.value : "");
  const save = async () => {
    setBusy(true);
    try { onSaved(await api.setCell(table.id, { document_id: doc.id, field, value })); notify("Value saved."); }
    catch (error) { notify(errorText(error), "error"); } finally { setBusy(false); }
  };
  return (
    <aside className="inspector" aria-labelledby="cell-title" onKeyDown={(event) => { if (event.key === "Escape") onClose(); }}>
      <header className="inspector__head">
        <div className="inspector__titles">
          <h2 id="cell-title" ref={heading} tabIndex={-1}>{field}</h2>
          <p>{doc.title}</p>
        </div>
        <button type="button" className="icon-button" aria-label="Close" onClick={onClose}><Icon name="close" /></button>
      </header>
      <div className="inspector__body">
        <p className={`cell-state cell-state--${kind}`}>
          {kind !== "empty" && kind !== "pending" ? <span className="cell-state__label"><Icon name={KINDS[kind].icon} size={13} />{KINDS[kind].label}</span> : null}
          <span>{explain}</span>
        </p>
        <label className="field">
          <span className="field__label">Value</span>
          <textarea value={value} rows={3} maxLength={600} onChange={(event) => setValue(event.target.value)} placeholder="Not found"
            onKeyDown={(event) => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && changed) { event.preventDefault(); void save(); } }} />
        </label>
        <div className="inspector__actions">
          <button type="button" className="button button--primary button--small" disabled={!changed || busy} onClick={() => void save()}>Save value</button>
          <button type="button" className="button button--small" disabled={!canRun || !exists} onClick={onRerun}><Icon name="refresh" size={13} />Look up again</button>
          {canSearchMore ? (
            <button type="button" className="button button--small" disabled={!canRun || !exists} onClick={onSearchAll} aria-label="Search whole document"
              data-tip="Reads every passage. Long documents can take a few minutes."><Icon name="search" size={13} />Search whole document</button>
          ) : null}
        </div>
        {kind === "missing" && exists ? (
          <button type="button" className="link-button inspector__figures" onClick={() => void lookInFigures()}
            data-tip="Asks in chat, with the pictures beside the answer so you can check them"><Icon name="crop" size={13} />Look in figures</button>
        ) : null}
        {searching ? <p className="inspector__searching" role="status"><span className="reading-lines" aria-hidden="true"><i /><i /><i /></span>Being looked up</p> : null}
        {cell?.alternatives?.length ? (
          <section className="inspector__evidence" aria-label="Other values">
            <h3 className="section-label">Also stated</h3>
            <ul className="inspector__others">
              {cell.alternatives.map((other) => (
                <li key={`${other.value}-${other.page}`}>
                  <strong>{other.value}</strong>
                  {exists ? <Link className="link-button" to={`/documents/${doc.id}?page=${other.page}`}
                    state={{ highlight: { page: other.page, rects: other.rects ?? [] } }}>page {other.page}</Link> : <span>page {other.page}</span>}
                  <button type="button" className="link-button" onClick={() => setValue(other.value)}>Use this value</button>
                  {other.quote ? <blockquote className="cell-quote cell-quote--small">{markEvidence(other.quote, other.value)}</blockquote> : null}
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {cell?.quote ? (
          <section className="inspector__evidence" aria-label="Passage">
            <h3 className="section-label">Passage{cell.page ? <span>page {cell.page}</span> : null}</h3>
            <blockquote className="cell-quote" ref={(element) => { element?.querySelector("mark")?.scrollIntoView?.({ block: "nearest" }); }}>
              {cell.status === "found" ? markEvidence(cell.quote, cell.value) : cell.quote}</blockquote>
            {exists && cell.page ? (
              <Link className="button button--small" to={`/documents/${doc.id}?page=${cell.page}`} state={{ highlight: { page: cell.page, rects: cell.rects } }}>
                <Icon name="book" size={14} />Open page {cell.page}</Link>
            ) : null}
          </section>
        ) : null}
        {cell?.model ? <p className="inspector__provenance">Filled by {cell.model.replace(/:latest$/, "")}.</p> : null}
      </div>
    </aside>
  );
}

function ChooseDocuments({ table, onClose, onSave }: { table: Comparison; onClose: () => void; onSave: (ids: string[]) => void }) {
  const { documents } = useAppData();
  const [chosen, setChosen] = useState(table.documents.map((doc) => doc.id));
  const listed = documents.filter((doc) => documentState(doc).tone === "ready" || chosen.includes(doc.id));
  return (
    <Dialog open title="Documents in this table" size="large" onClose={onClose} actions={<>
      <button type="button" className="button button--ghost" onClick={onClose}>Cancel</button>
      <button type="button" className="button button--primary" disabled={!chosen.length} onClick={() => onSave(chosen)}>Save</button>
    </>}>
      <p className="field__help">New documents are filled when you choose Fill. Values already found are kept.</p>
      <ul className="picker" aria-label="Documents">
        {listed.map((doc) => {
          const checked = chosen.includes(doc.id);
          return (
            <li key={doc.id}>
              <label className={checked ? "picker__row picker__row--checked" : "picker__row"}>
                <input type="checkbox" checked={checked} disabled={!checked && chosen.length >= MAX_DOCUMENTS}
                  onChange={() => setChosen((current) => checked ? current.filter((id) => id !== doc.id) : [...current, doc.id])} />
                <Cover document={doc} size="tiny" />
                <span className="picker__main"><span className="picker__title">{doc.title}</span><span className="picker__meta">{doc.page_count ?? "?"} pages</span></span>
              </label>
            </li>
          );
        })}
      </ul>
    </Dialog>
  );
}
