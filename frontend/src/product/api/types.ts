export type DocumentStatus = "queued" | "processing" | "ready" | "failed" | "cancelled";

export interface LibraryDocument {
  id: string;
  title: string;
  filename: string;
  size_bytes: number;
  page_count: number | null;
  status: DocumentStatus;
  stage: "reading" | "embedding" | null;
  progress: number;
  error_code: string | null;
  warnings: string[];
  text_page_count: number;
  chunk_count: number;
  embedding_model: string | null;
  created_at: number;
  updated_at: number;
  indexed_at: number | null;
  has_cover: boolean;
  outline_source: "bookmarks" | "headings" | null;
}

export interface ModelInfo {
  name: string;
  size_bytes: number;
  family: string;
  parameter_size: string;
  quantization: string;
  capabilities: string[];
  context_length: number | null;
  /** The thinking choices this model really offers ("off", "on" or levels); empty if it cannot think. */
  thinking_options?: ThinkingChoice[];
}

export type ThinkingChoice = "off" | "on" | "low" | "medium" | "high" | "max";

export interface Generation {
  profiles?: Record<string, { model: string; has_key: boolean; unavailable: boolean }>;
  provider: string;
  model: string;
  has_key: boolean;
  persistent: boolean;
  providers: string[];
}

export interface AppStatus {
  runtime?: "managed" | "external" | "starting" | "unhealthy" | "missing" | "stopped" | null;
  generation?: Generation;
  vision_provider?: Generation;
  cloud_search?: Generation;
  search_failure?: string | null;
  compact_available?: boolean;
  keyword_only?: boolean;
  version: string;
  ollama: { reachable: boolean; version: string | null; url: string; error: string | null };
  models: ModelInfo[];
  chat_model: { name: string | null; configured: string | null };
  embedding_model: { name: string | null; configured: string | null };
  recommended: { chat: string; embedding: string };
  library: { documents: number; processing: number };
  storage: { library: string; data: string };
  research_enabled: boolean;
  research_error?: string | null;
  /** Every model that can embed passages or pictures, including the experimental research ones. */
  search_models?: SearchModel[];
  /** How search is set up and how far picture indexing has got; null while Ollama is away. */
  retrieval?: Retrieval | null;
  /** The default thinking choice and whether memory is on (Settings). */
  thinking?: ThinkingChoice;
  memory_enabled?: boolean;
}

export interface SearchModel {
  name: string;
  size_bytes: number;
  parameter_size: string;
  /** Can index passages. */
  text: boolean;
  /** Can embed pictures. */
  pictures: boolean;
  /** One model for both. */
  multimodal: boolean;
  experimental: boolean;
}

export type RetrievalMode = "unified" | "specialized" | "text";

export interface Retrieval {
  /** The configuration in effect; ``chosen`` is null while it is picked automatically. */
  mode: RetrievalMode;
  chosen: RetrievalMode | null;
  visual_model: string | null;
  active_text_model: string | null;
  active_visual_model: string | null;
  /** Pictures can be found from their pixels, not only their captions. */
  pixel_search: boolean;
  /** Related pictures may be added to answers that did not ask for them. */
  unasked_pictures: boolean;
  /** A replacement index is being built while the current one stays in use. */
  switching: boolean;
  figures: { total: number; indexed: number; failed: number; documents_pending: number };
  problem: string | null;
}

export interface Settings {
  keyword_only?: boolean;
  chat_model: string | null;
  embedding_model: string | null;
  temperature: number;
  context_window: number;
  max_answer_tokens: number;
  sources_per_answer: number;
  keep_alive: string;
  /** The model that looks at figures; null picks one that can read images. */
  vision_model: string | null;
  thinking: ThinkingChoice;
  memory_enabled: boolean;
  retrieval_mode?: RetrievalMode | null;
  visual_model?: string | null;
}

export interface MemoryEntry {
  id: string;
  text: string;
  enabled: boolean;
  source: "chat" | "typed";
  created_at: number;
  updated_at: number;
}

export interface Source {
  n: number;
  document_id: string;
  document_title: string;
  page: number;
  text: string;
  rects: number[][];
  cited: boolean;
  /** "figure": a region of the page that was given to a vision model as an image. */
  kind?: "figure";
  viewed?: boolean;
  /** A figure the application chose for the question (not one the reader selected). */
  auto?: boolean;
  /** A chosen figure the answer did not need; offered behind "more figures". */
  extra?: boolean;
  /** A related or similar picture added by the application. The answering model never saw it. */
  supporting?: boolean;
  /** Whether a chosen figure was found from its pixels or only from the words describing it. */
  found_by?: "pixels" | "caption";
  /** What the vision model reported seeing in it. */
  observation?: string;
  /** A freeform outline in PDF coordinates, when the picture is not rectangular. */
  shape?: number[][];
}

export interface Notice {
  code: string;
  count?: number;
  document_id?: string;
  document_title?: string;
  message?: string;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  status: "complete" | "streaming" | "stopped" | "failed";
  mode: "general" | "documents" | null;
  model: string | null;
  sources: Source[];
  scope: string[];
  notices: Notice[];
  error_code: string | null;
  created_at: number;
  quote?: Asked | null;
  /** The model's own reasoning, when it was asked to think. Never part of the answer. */
  thinking?: string;
  thinking_ms?: number | null;
}

/** Where a conversation's title came from: written automatically, by the model, or chosen by the user. */
export type TitleSource = "auto" | "model" | "manual" | "legacy";

export interface ConversationSummary {
  id: string;
  title: string;
  title_source?: TitleSource;
  created_at: number;
  updated_at: number;
  document_count: number;
  message_count: number;
  document_ids: string[];
}

export interface Conversation {
  id: string;
  title: string;
  title_source?: TitleSource;
  created_at: number;
  updated_at: number;
  documents: LibraryDocument[];
  messages: Message[];
  /** This conversation's thinking choice, if one was made; otherwise the default from Settings. */
  thinking?: ThinkingChoice | null;
}

export type AnswerEvent =
  | { type: "accepted"; user_message_id: string; message_id: string }
  | { type: "start"; message_id: string; mode: "general" | "documents"; model: string; sources: Source[]; notices: Notice[]; thinking?: boolean }
  | { type: "thinking"; text: string }
  | { type: "delta"; text: string }
  /** A vision model is being tested for the first time before it is given a figure. */
  | { type: "status"; stage: "checking_vision"; model: string }
  | { type: "status"; stage: "finding_figures" }
  | { type: "status"; stage: "examining_figures"; model: string; step: number; steps: number }
  | { type: "done"; message: Message }
  | { type: "error"; code: string; message: string; message_record?: Message }
  /** Sent after the answer, once the conversation has been named. */
  | { type: "title"; conversation_id: string; title: string };

export type PullEvent =
  | { type: "progress"; status?: string; total?: number; completed?: number }
  | { type: "done"; name: string }
  | { type: "error"; code: string; message: string };

export interface Quote {
  document_id: string;
  page: number;
  text: string;
  rects: number[][];
  /** A selected area of the page (one rectangle); `text` is its caption, if it has one. */
  kind?: "figure";
  shape?: number[][];
  /** On a stored question: the document's name when it was asked, kept if the document is removed. */
  document_title?: string;
}

/** Several selections asked about together, in the order they were collected. */
export interface QuoteSet {
  kind: "set";
  items: Quote[];
}

export type Asked = Quote | QuoteSet;

export interface RegionView {
  rect: number[];
  shape: number[][] | null;
  image: string;
  width: number;
  height: number;
  text: string;
  caption: string;
}

export interface VisionStatus {
  cloud?: boolean;
  /** Installed models that list image input, with the result of the reading test (null: not tested yet). */
  models: Array<{ name: string; reads_images: boolean | null }>;
  /** The model a figure question would go to, as far as is known; null if none can. */
  model: string | null;
  chosen: string | null;
}

export interface OutlineEntry {
  title: string;
  page: number;
  level: number;
  rect?: number[];
}

export type NoteKind = "highlight" | "passage" | "answer" | "note" | "figure";
export type NoteColor = "yellow" | "green" | "blue" | "pink";

export interface Note {
  id: string;
  kind: NoteKind;
  document_id: string | null;
  document_title: string | null;
  page: number | null;
  rects: number[][];
  quote: string;
  body: string;
  color: NoteColor;
  /** A saved figure keeps a small picture of its region. */
  has_image?: boolean;
  shape?: number[][];
  conversation_id: string | null;
  message_id: string | null;
  sources: Source[];
  created_at: number;
  updated_at: number;
}

export interface PassageResult {
  chunk_id: number;
  document_id: string;
  document_title: string;
  page: number;
  text: string;
  rects: number[][];
  match: "wording" | "meaning" | "both";
}

export interface SearchResults {
  query: string;
  terms: string[];
  semantic: boolean;
  passages: PassageResult[];
  documents: LibraryDocument[];
  conversations: Array<{ id: string; title: string; updated_at: number; message_id: string | null; snippet: string | null }>;
  notes: Note[];
}

export interface KeyPoint { text: string; cited: number[] }

export interface Overview {
  document_id: string;
  model: string;
  summary: string;
  key_points: KeyPoint[];
  questions: string[];
  sources: Source[];
  created_at: number;
  stale: boolean;
}

export interface Card {
  id: string;
  front: string;
  back: string;
  document_id: string | null;
  document_title: string | null;
  page: number | null;
  quote: string;
  rects: number[][];
  box: number;
  due_at: number;
  reviews: number;
  lapses: number;
  reviewed_at: number | null;
  /** The question is about the picture at ``rects``. */
  visual?: boolean;
  shape?: number[][] | null;
}

export interface DeckSummary {
  id: string;
  title: string;
  document_ids: string[];
  created_at: number;
  updated_at: number;
  total: number;
  due: number;
  new: number;
  /** Cards forgotten at least once; cards on an interval of 8 days or longer; when the next one returns. */
  difficult?: number;
  settled?: number;
  next_due?: number | null;
}

export interface Deck extends DeckSummary { cards: Card[] }

export interface ComparisonCell {
  document_id: string;
  field: string;
  status: "found" | "not_found" | "failed";
  value: string;
  verified: boolean;
  page: number | null;
  quote: string;
  rects: number[][];
  model: string | null;
  /** Why the cell has its state: "partial" (some wording found), "unsupported" (no passage backs it),
   *  "manual" (edited), "not_stated", "no_passages", or why it could not be checked. */
  reason?: CellReason | null;
  /** How many of the document's passages were read for this cell, of how many there are. */
  searched?: number | null;
  total?: number | null;
  /** Different values the document also states for the same field. */
  alternatives?: Array<{ value: string; page: number; quote?: string; rects?: number[][] }>;
}

export type CellReason = "extracted" | "legacy_review" | "partial" | "unsupported" | "manual" | "not_stated" | "no_passages" | "not_searchable" | "removed"
  | "model_error" | "unreadable_reply" | "number_mismatch" | "not_a_date" | "not_a_quantity" | "title_only" | "only_planned" | "several_values" | "relation_unconfirmed" | "file_details" | "pictures";

export interface StudyActivity {
  /** Reviews per day, oldest first, ending today. */
  days: number[];
  /** Cards due today (including overdue), then on each of the next seven days. */
  forecast: number[];
  reviewed_today: number;
  streak: number;
  recall: number | null;
  reviews: number;
  cards: number;
  settled: number;
  new: number;
  since: number | null;
}

export interface ComparisonSummary {
  id: string;
  title: string;
  document_ids: string[];
  fields: string[];
  created_at: number;
  updated_at: number;
}

/** A table being filled. It belongs to the application, not to the page that started it. */
export interface ComparisonJob {
  comparison_id: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled" | "interrupted";
  total: number;
  done: number;
  remaining: Array<{ document_id: string; field: string }>;
  current: { document_id: string; field: string } | null;
  error: { code: string; message: string } | null;
  updated_at: number;
  title?: string;
}

export interface Comparison {
  job?: ComparisonJob | null;
  id: string;
  title: string;
  fields: string[];
  created_at: number;
  updated_at: number;
  documents: Array<LibraryDocument | { id: string; title: string; status: "missing" }>;
  cells: ComparisonCell[];
}

export type ToolEvent<T> =
  | { type: "progress"; stage?: string; step?: number; steps?: number; cards?: number; passages?: number }
  | { type: "created"; deck_id: string; steps: number }
  | { type: "start"; total: number }
  | { type: "cell"; index: number; total: number; cell: ComparisonCell }
  | { type: "done"; overview?: Overview; deck?: Deck; comparison?: Comparison; rejected?: number } & Partial<T>
  | { type: "error"; code: string; message: string };
