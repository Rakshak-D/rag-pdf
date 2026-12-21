import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { api } from "./api/client";
import type { AppStatus, ComparisonJob, ConversationSummary, LibraryDocument } from "./api/types";
import { onTitle } from "./chat/streams";
import { documentsPresent, reconcileEvidence } from "./collect/availability";
import { errorText } from "./format";

export interface Toast {
  id: number;
  text: string;
  tone: "info" | "error";
}

export interface Upload {
  key: string;
  name: string;
  error: string | null;
}

interface AppDataValue {
  status: AppStatus | null;
  statusError: string | null;
  refreshStatus: (fresh?: boolean) => Promise<AppStatus | null>;
  documents: LibraryDocument[];
  documentsLoaded: boolean;
  refreshDocuments: () => Promise<void>;
  conversations: ConversationSummary[];
  conversationsLoaded: boolean;
  refreshConversations: () => Promise<void>;
  uploads: Upload[];
  uploadFiles: (files: File[]) => Promise<LibraryDocument[]>;
  toasts: Toast[];
  notify: (text: string, tone?: Toast["tone"]) => void;
  dismiss: (id: number) => void;
  studyDue: number;
  refreshStudy: () => Promise<void>;
  /** Comparison tables being filled or waiting their turn. */
  jobs: ComparisonJob[];
  refreshJobs: () => Promise<void>;
}

const AppDataContext = createContext<AppDataValue | null>(null);

const POLL_ACTIVE_MS = 1200;
const STATUS_RETRY_MS = 15000;

function active(documents: LibraryDocument[]): boolean {
  return documents.some((doc) => doc.status === "queued" || doc.status === "processing");
}

export function AppDataProvider({ children }: { children: ReactNode }) {
  const location = useLocation();
  const currentPath = useRef(location.pathname);
  useEffect(() => { currentPath.current = location.pathname; }, [location.pathname]);
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [documents, setDocuments] = useState<LibraryDocument[]>([]);
  const [documentsLoaded, setDocumentsLoaded] = useState(false);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [conversationsLoaded, setConversationsLoaded] = useState(false);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [studyDue, setStudyDue] = useState(0);
  const [jobs, setJobs] = useState<ComparisonJob[]>([]);
  const watched = useRef(new Map<string, string>());
  const toastId = useRef(0);
  const documentsInFlight = useRef<Promise<void> | null>(null);
  const statusInFlight = useRef<Promise<AppStatus | null> | null>(null);

  const notify = useCallback((text: string, tone: Toast["tone"] = "info") => {
    const id = ++toastId.current;
    setToasts((current) => [...current.slice(-3), { id, text, tone }]);
    window.setTimeout(() => setToasts((current) => current.filter((toast) => toast.id !== id)), tone === "error" ? 7000 : 4000);
  }, []);
  const dismiss = useCallback((id: number) => setToasts((current) => current.filter((toast) => toast.id !== id)), []);

  const refreshStatus = useCallback((fresh = false) => {
    // A write must not join an older in-flight GET or let that GET replace the result.
    if (!fresh && statusInFlight.current) return statusInFlight.current;
    const task: Promise<AppStatus | null> = api.status().then((value) => {
      if (statusInFlight.current === task) {
        setStatus(value);
        setStatusError(null);
      }
      return value;
    }).catch((error: unknown) => {
      if (statusInFlight.current === task) setStatusError(errorText(error));
      return null;
    }).finally(() => {
      if (statusInFlight.current === task) statusInFlight.current = null;
    });
    statusInFlight.current = task;
    return task;
  }, []);

  const refreshDocuments = useCallback(() => {
    if (documentsInFlight.current) return documentsInFlight.current;
    const task = api.documents().then((value) => {
      setDocuments(value);
      setDocumentsLoaded(true);
    }).catch(() => undefined).finally(() => { documentsInFlight.current = null; });
    documentsInFlight.current = task;
    return task;
  }, []);

  const refreshConversations = useCallback(async () => {
    try {
      setConversations(await api.conversations());
      setConversationsLoaded(true);
    } catch {
      // The sidebar keeps its last known list; the status banner reports a server outage.
    }
  }, []);

  const refreshStudy = useCallback(async () => {
    try {
      setStudyDue((await api.decks()).due);
    } catch {
      // The badge keeps its last value.
    }
  }, []);

  const refreshJobs = useCallback(async () => {
    let next: ComparisonJob[];
    try { next = await api.jobs(); } catch { return; }
    const ids = new Set(next.map((job) => job.comparison_id));
    // A table that stopped while the reader was elsewhere is reported once, with how it ended.
    for (const [id, title] of watched.current) {
      if (ids.has(id)) continue;
      watched.current.delete(id);
      if (currentPath.current === `/compare/${id}`) continue;
      api.comparison(id).then((table) => {
        if (table.job?.status === "completed") notify(`“${title}” is filled. It is in Compare.`);
        else if (table.job?.status === "failed") notify(`“${title}” stopped: ${table.job.error?.message ?? "it could not be filled."}`, "error");
      }).catch(() => undefined);
    }
    for (const job of next) watched.current.set(job.comparison_id, job.title ?? "Comparison");
    setJobs((current) => (JSON.stringify(current) === JSON.stringify(next) ? current : next));
  }, [notify]);

  useEffect(() => {
    void refreshStatus();
    void refreshDocuments();
    void refreshConversations();
    void refreshStudy();
    void refreshJobs();
    const onFocus = () => { void refreshStatus(); void refreshDocuments(); void refreshStudy(); void refreshJobs(); };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [refreshConversations, refreshDocuments, refreshStatus, refreshStudy, refreshJobs]);

  // Collected and unsent evidence follows the library: what a removed document left behind is dropped.
  useEffect(() => {
    if (!documentsLoaded) return;
    const library = new Set(documents.map((doc) => doc.id));
    documentsPresent(library);
    void reconcileEvidence(library, (count) => {
      if (count) notify(`Removed ${count} collected ${count === 1 ? "selection" : "selections"}: the document is no longer in the library.`);
    });
  }, [documents, documentsLoaded, notify]);

  // Asked only while a table is being filled; an idle application stays quiet.
  const filling = jobs.length > 0;
  useEffect(() => {
    if (!filling) return undefined;
    const timer = window.setInterval(() => { if (!document.hidden) void refreshJobs(); }, 2000);
    return () => window.clearInterval(timer);
  }, [filling, refreshJobs]);

  // A conversation named after its first answer: show the title at once, without another request.
  useEffect(() => onTitle((id, title) => {
    setConversations((current) => current.map((item) => (item.id === id ? { ...item, title, title_source: "model" } : item)));
  }), []);

  // Poll documents only while one is being prepared.
  const polling = active(documents) || uploads.length > 0;
  useEffect(() => {
    if (!polling) return undefined;
    const timer = window.setInterval(() => {
      if (!document.hidden) void refreshDocuments();
    }, POLL_ACTIVE_MS);
    return () => window.clearInterval(timer);
  }, [polling, refreshDocuments]);

  // Re-check Ollama periodically only while something needs it.
  const needsStatus = statusError !== null || (status !== null && (status.runtime === "starting" || (!status.generation?.model && !status.chat_model.name) || (!status.keyword_only && !status.embedding_model.name)));
  useEffect(() => {
    if (!needsStatus) return undefined;
    const timer = window.setInterval(() => { if (!document.hidden) void refreshStatus(); }, STATUS_RETRY_MS);
    return () => window.clearInterval(timer);
  }, [needsStatus, refreshStatus]);

  const uploadFiles = useCallback(async (files: File[]) => {
    const accepted: LibraryDocument[] = [];
    const items = files.map((file, index) => ({ file, key: `${Date.now()}-${index}-${file.name}` }));
    setUploads((current) => [...current, ...items.map(({ file, key }) => ({ key, name: file.name, error: null }))]);
    for (const { file, key } of items) {
      if (!file.name.toLowerCase().endsWith(".pdf") && file.type !== "application/pdf") {
        notify(`${file.name} is not a PDF.`, "error");
        setUploads((current) => current.filter((item) => item.key !== key));
        continue;
      }
      try {
        const result = await api.upload(file);
        accepted.push(result.document);
        setDocuments((current) => [result.document, ...current.filter((doc) => doc.id !== result.document.id)]);
        if (!result.created) notify(`“${result.document.title}” is already in your library.`);
      } catch (error) {
        notify(`${file.name}: ${errorText(error)}`, "error");
      } finally {
        setUploads((current) => current.filter((item) => item.key !== key));
      }
    }
    void refreshDocuments();
    return accepted;
  }, [notify, refreshDocuments]);

  const value = useMemo<AppDataValue>(() => ({
    status, statusError, refreshStatus, documents, documentsLoaded, refreshDocuments,
    conversations, conversationsLoaded, refreshConversations, uploads, uploadFiles, toasts, notify, dismiss, studyDue, refreshStudy,
    jobs, refreshJobs,
  }), [status, statusError, refreshStatus, documents, documentsLoaded, refreshDocuments, conversations,
    conversationsLoaded, refreshConversations, uploads, uploadFiles, toasts, notify, dismiss, studyDue, refreshStudy, jobs, refreshJobs]);

  return <AppDataContext.Provider value={value}>{children}</AppDataContext.Provider>;
}

export function useAppData(): AppDataValue {
  const value = useContext(AppDataContext);
  if (!value) throw new Error("useAppData must be used inside AppDataProvider");
  return value;
}
