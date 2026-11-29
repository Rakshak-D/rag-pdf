import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api/client";
import type { AppStatus, ConversationSummary, LibraryDocument } from "./api/types";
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
  refreshStatus: () => Promise<AppStatus | null>;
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
}

const AppDataContext = createContext<AppDataValue | null>(null);

const POLL_ACTIVE_MS = 1200;
const STATUS_RETRY_MS = 15000;

function active(documents: LibraryDocument[]): boolean {
  return documents.some((doc) => doc.status === "queued" || doc.status === "processing");
}

export function AppDataProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AppStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [documents, setDocuments] = useState<LibraryDocument[]>([]);
  const [documentsLoaded, setDocumentsLoaded] = useState(false);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [conversationsLoaded, setConversationsLoaded] = useState(false);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const toastId = useRef(0);
  const documentsInFlight = useRef<Promise<void> | null>(null);
  const statusInFlight = useRef<Promise<AppStatus | null> | null>(null);

  const notify = useCallback((text: string, tone: Toast["tone"] = "info") => {
    const id = ++toastId.current;
    setToasts((current) => [...current.slice(-3), { id, text, tone }]);
    window.setTimeout(() => setToasts((current) => current.filter((toast) => toast.id !== id)), tone === "error" ? 7000 : 4000);
  }, []);
  const dismiss = useCallback((id: number) => setToasts((current) => current.filter((toast) => toast.id !== id)), []);

  const refreshStatus = useCallback(() => {
    // Coalesce concurrent callers into one request.
    if (statusInFlight.current) return statusInFlight.current;
    const task = api.status().then((value) => {
      setStatus(value);
      setStatusError(null);
      return value;
    }).catch((error: unknown) => {
      setStatusError(errorText(error));
      return null;
    }).finally(() => { statusInFlight.current = null; });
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

  useEffect(() => {
    void refreshStatus();
    void refreshDocuments();
    void refreshConversations();
    const onFocus = () => { void refreshStatus(); void refreshDocuments(); };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [refreshConversations, refreshDocuments, refreshStatus]);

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
  const needsStatus = statusError !== null || (status !== null && (!status.ollama.reachable || !status.chat_model.name || !status.embedding_model.name));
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
    conversations, conversationsLoaded, refreshConversations, uploads, uploadFiles, toasts, notify, dismiss,
  }), [status, statusError, refreshStatus, documents, documentsLoaded, refreshDocuments, conversations,
    conversationsLoaded, refreshConversations, uploads, uploadFiles, toasts, notify, dismiss]);

  return <AppDataContext.Provider value={value}>{children}</AppDataContext.Provider>;
}

export function useAppData(): AppDataValue {
  const value = useContext(AppDataContext);
  if (!value) throw new Error("useAppData must be used inside AppDataProvider");
  return value;
}
