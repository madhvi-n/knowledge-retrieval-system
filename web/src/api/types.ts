export type Role = "admin" | "editor" | "reader";

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  totp_enabled: boolean;
  must_change_password: boolean;
}

export interface CollectionRef {
  id: string;
  name: string;
}

export interface Me {
  user: User;
  csrf_token: string;
  readable_collections: CollectionRef[];
  editable_collection_ids: string[];
}

export interface Status {
  state: "empty" | "indexing" | "ready";
  documents: number;
  passages: number;
  running_jobs: number;
  embedding_model: string;
  answer_model: string;
  embedding_provider?: string;
  answer_provider?: string;
}

/** A passage sent to the model, with why it was chosen. */
export interface Source {
  n: number;
  chunk_id: string | null;
  document_id: string | null;
  document: string | null;
  page: number | null;
  text: string | null;
  highlight: string | null;
  dense_rank: number | null;
  dense_score: number | null;
  sparse_rank: number | null;
  sparse_score: number | null;
  fused_rank: number | null;
  rrf_score: number | null;
  relevance: number | null;
  final_rank: number | null;
  cited?: boolean;
  available?: boolean; // false when an old answer's passage can no longer be shown
}

export type Stage = "searching_meaning" | "searching_keywords" | "merging" | "writing";

export interface DoneInfo {
  message_id: string;
  conversation_id: string;
  cited: number[];
  model: string;
  provider: string;
  latency_ms: number;
  ttft_ms: number | null;
  abstained: boolean;
  text: string;
  highlights: Record<string, string>;
}

export type AskEvent =
  | { event: "stage"; stage: Stage }
  | { event: "sources"; passages: Source[] }
  | { event: "delta"; text: string }
  | { event: "notice"; kind: "cached" | "fallback_used"; message: string }
  | ({ event: "done" } & DoneInfo)
  | { event: "error"; code: string; message: string };

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: string;
}

export interface StoredSource {
  n: number;
  chunk_id: string | null;
  cited: boolean;
  available: boolean;
  document: string | null;
  document_id: string | null;
  page: number | null;
  text: string | null;
  highlight: string | null;
  dense_rank: number | null;
  sparse_rank: number | null;
  fused_rank: number | null;
  final_rank: number | null;
  scores: { dense_score: number | null; sparse_score: number | null; rrf_score: number | null; relevance: number | null } | null;
}

export interface StoredMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  model: string | null;
  provider: string | null;
  cached: boolean;
  abstained: boolean;
  latency_ms: number | null;
  ttft_ms: number | null;
  feedback: "up" | "down" | null;
  sources: StoredSource[];
}

export interface StoredConversation extends ConversationSummary {
  messages: StoredMessage[];
}

// ---- documents ----

export type DocStatus = "queued" | "processing" | "ready" | "failed";

export interface DocRow {
  id: string;
  name: string;
  status: DocStatus;
  error: string | null;
  pages: number | null;
  chunks: number | null;
  mime_type: string | null;
  size_bytes: number | null;
  updated_by: string | null;
  updated_at: string;
}

export interface JobRow {
  id: string;
  document_id: string;
  document_name: string;
  state: "queued" | "processing" | "done" | "failed";
  stage: string | null;
  progress: number;
  attempts: number;
  error: string | null;
}

export interface UploadResult {
  name: string;
  status: "queued" | "skipped" | "rejected";
  document_id: string | null;
  reason: string | null;
}

export interface Passage {
  id: string;
  ordinal: number;
  page: number | null;
  heading_path: string | null;
  token_count: number;
  text: string | null;
  muted: [number, number][];
}

export interface VersionRow {
  id: string;
  size_bytes: number;
  mime_type: string;
  pages: number | null;
  chunks: number | null;
  uploaded_by_name: string | null;
  uploaded_at: string;
  replaced_at: string | null;
}

export interface DocDetail {
  id: string;
  collection_id: string;
  name: string;
  status: DocStatus;
  error: string | null;
  current_version_id: string | null;
  pages: number | null;
  can_edit: boolean;
  passages: Passage[];
  versions: VersionRow[];
}

// ---- settings ----

export type SettingValue = number | boolean | string;

export interface FieldInfo {
  name: string;
  default: SettingValue;
  min?: number;
  max?: number;
  choices?: SettingValue[];
  needs_reindex: boolean;
}

export interface SettingsData {
  settings: Record<string, SettingValue>;
  system_prompt: string;
  default_system_prompt: string;
  fields: FieldInfo[];
  answer_models: string[] | null;
  embedding_models: string[] | null;
}

export interface Estimate {
  changed: string[];
  needs_reindex: boolean;
  documents: number;
  passages_now: number;
  passages_after: number;
  tokens_to_embed: number;
  cost_usd: number;
  minutes: number;
  assumptions: { usd_per_million_tokens: number; tokens_per_minute: number };
}

export interface HistoryRow {
  id: string;
  changed_at: string;
  changed_by: string | null;
  changes: { field: string; from: SettingValue | null; to: SettingValue | null }[];
}

// ---- account ----

export interface SessionInfo {
  id: string;
  created_at: string;
  last_seen_at: string;
  ip: string | null;
  user_agent: string | null;
  current: boolean;
}
