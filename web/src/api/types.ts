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
