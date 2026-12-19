export type SourceType = 'recall' | 'label';
export type SourceStatus = {
  status: 'success' | 'no_matches' | 'failed' | 'not_requested';
  displayed_count?: number;
  total_count?: number | null;
  fetched_at?: string | null;
  last_updated?: string | null;
  error_code?: string | null;
  cached?: boolean;
};
export type Citation = { marker: string; source_type: SourceType; source_id: string; record_key: string; section?: string | null; score: number; excerpt: string };
export type EvidenceRecord = {
  record_key: string; source_type: SourceType; source_id: string; endpoint: string;
  fetched_at: string; source_last_updated?: string | null; display: Record<string, unknown>; raw: Record<string, unknown>;
};
export type LookupResponse = {
  state: 'answered' | 'evidence_only' | 'needs_clarification' | 'unsupported_query' | 'no_matches' | 'insufficient_confidence' | 'partial' | 'failed';
  code?: string | null; answer_markdown?: string | null; safety_notice?: string | null; message?: string | null;
  clarification_message?: string | null; candidates?: string[]; selection_token?: string | null; resolved_medication?: string | null;
  requested_topics?: string[]; unanswered_topics?: string[]; retrieved_record_count?: number;
  refusal_reason?: string | null; top_score?: number | null;
  threshold?: number | null; citations: Citation[]; sources: { recalls: SourceStatus; labels: SourceStatus };
  records: EvidenceRecord[]; warnings: string[];
};

export type ImageExtractionResponse = {
  text: string;
  candidates: string[];
  warnings: string[];
};
