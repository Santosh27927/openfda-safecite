import type { ImageExtractionResponse, LookupResponse } from '../types/safecite';

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function validateLookupResponse(value: unknown): LookupResponse {
  if (!isObject(value) || typeof value.state !== 'string') throw new Error('SafeCite returned an invalid response.');
  const allowed = ['answered', 'evidence_only', 'needs_clarification', 'unsupported_query', 'no_matches', 'insufficient_confidence', 'partial', 'failed'];
  if (!allowed.includes(value.state) || !Array.isArray(value.citations) || !Array.isArray(value.records) || !Array.isArray(value.warnings) || !isObject(value.sources)) {
    throw new Error('SafeCite returned an invalid response.');
  }
  for (const field of ['code', 'answer_markdown', 'safety_notice', 'message', 'clarification_message', 'resolved_medication', 'selection_token', 'refusal_reason']) {
    if (value[field] !== undefined && value[field] !== null && typeof value[field] !== 'string') {
      throw new Error('SafeCite returned invalid response text.');
    }
  }
  if (typeof value.resolved_medication === 'string' && value.resolved_medication.length > 100 ||
    typeof value.selection_token === 'string' && value.selection_token.length > 2000) {
    throw new Error('SafeCite returned invalid response details.');
  }
  const markers = new Set<string>();
  for (const [index, citation] of value.citations.entries()) {
    if (!isObject(citation) || typeof citation.marker !== 'string' || !/^\[\d+\]$/.test(citation.marker) ||
      typeof citation.record_key !== 'string' || typeof citation.source_id !== 'string' || !['recall', 'label'].includes(String(citation.source_type)) ||
      typeof citation.excerpt !== 'string' || !citation.excerpt.trim() ||
      citation.marker !== `[${index + 1}]` || typeof citation.score !== 'number' || !Number.isFinite(citation.score) || citation.score < 0 || citation.score > 1 || markers.has(citation.marker)) {
      throw new Error('SafeCite returned an invalid citation map.');
    }
    if (citation.section != null && typeof citation.section !== 'string') throw new Error('SafeCite returned an invalid citation section.');
    markers.add(citation.marker);
  }
  for (const record of value.records) {
    if (!isObject(record) || typeof record.record_key !== 'string' || typeof record.source_id !== 'string' ||
      !['recall', 'label'].includes(String(record.source_type)) || typeof record.endpoint !== 'string' ||
      typeof record.fetched_at !== 'string' || !isObject(record.display) || !isObject(record.raw)) {
      throw new Error('SafeCite returned invalid FDA records.');
    }
  }
  const answer = value.answer_markdown;
  const hasAnswer = typeof answer === 'string' && Boolean(answer.trim());
  if ((answer != null && !hasAnswer) || (hasAnswer && !['answered', 'partial'].includes(value.state)) ||
    (value.state === 'answered' && !hasAnswer) || (hasAnswer !== Boolean(value.citations.length))) {
    throw new Error('SafeCite returned an incomplete answer.');
  }
  if ([value.top_score, value.threshold].some((score) => score != null &&
    (typeof score !== 'number' || !Number.isFinite(score) || score < 0 || score > 1))) {
    throw new Error('SafeCite returned an invalid relevance score.');
  }
  const recordsByKey = new Map(value.records.filter(isObject).map((record) => [record.record_key, record]));
  if (recordsByKey.size !== value.records.length) throw new Error('SafeCite returned duplicate FDA records.');
  if (value.citations.some((citation) => {
    if (!isObject(citation)) return true;
    const record = recordsByKey.get(citation.record_key);
    return !record || record.source_id !== citation.source_id || record.source_type !== citation.source_type;
  })) {
    throw new Error('SafeCite returned an unresolved citation.');
  }
  for (const sourceName of ['recalls', 'labels']) {
    const source = value.sources[sourceName];
    if (!isObject(source) || !['success', 'no_matches', 'failed', 'not_requested'].includes(String(source.status))) {
      throw new Error('SafeCite returned invalid source status.');
    }
    if ([source.displayed_count, source.total_count].some((count) => count != null &&
      (typeof count !== 'number' || !Number.isInteger(count) || count < 0)) ||
      (source.error_code != null && typeof source.error_code !== 'string') || (source.cached != null && typeof source.cached !== 'boolean')) {
      throw new Error('SafeCite returned invalid source details.');
    }
  }
  if (value.warnings.some((warning) => typeof warning !== 'string') ||
    (value.candidates !== undefined && (!Array.isArray(value.candidates) || value.candidates.some((candidate) => typeof candidate !== 'string'))) ||
    (value.selection_token != null && (!Array.isArray(value.candidates) || value.candidates.length === 0)) ||
    ['requested_topics', 'unanswered_topics'].some((field) => value[field] !== undefined &&
      (!Array.isArray(value[field]) || value[field].some((topic) => typeof topic !== 'string'))) ||
    (value.retrieved_record_count !== undefined && (!Number.isInteger(value.retrieved_record_count) ||
      (value.retrieved_record_count as number) < value.records.length))) {
    throw new Error('SafeCite returned invalid response details.');
  }
  return value as unknown as LookupResponse;
}

async function responseErrorMessage(response: Response, invalidMessage: string, fallback: string, preferDetailFor422 = false): Promise<string> {
  if (response.status === 422) {
    if (preferDetailFor422) {
      try {
        const body: unknown = await response.json();
        if (isObject(body) && typeof body.detail === 'string' && body.detail.trim()) return body.detail;
      } catch {
        // Fall back to the endpoint-specific validation message.
      }
    }
    return invalidMessage;
  }
  if (response.status === 429) {
    try {
      const body: unknown = await response.json();
      if (isObject(body) && typeof body.detail === 'string') return body.detail;
    } catch {
      // Fall through to the readable rate-limit message.
    }
    return 'Too many lookup requests. Please wait a minute and retry.';
  }
  try {
    const body: unknown = await response.json();
    if (isObject(body) && typeof body.detail === 'string') return body.detail;
  } catch {
    // Fall back to the generic message for non-JSON edge responses.
  }
  return fallback;
}

async function requestLookup(path: string, body: Record<string, string | boolean>, invalidMessage: string, signal?: AbortSignal): Promise<LookupResponse> {
  const response = await fetch(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  });
  if (!response.ok) throw new Error(await responseErrorMessage(response, invalidMessage, 'SafeCite could not complete this lookup. Please try again.'));
  return validateLookupResponse(await response.json());
}

export function lookup(query: string, signal?: AbortSignal, selectedMedication?: string, selectionToken?: string): Promise<LookupResponse> {
  return requestLookup('/api/v1/safecite/lookup', { query, include_raw: false,
    ...(selectedMedication ? { selected_medication: selectedMedication } : {}),
    ...(selectionToken ? { selection_token: selectionToken } : {}) },
    'Please enter a valid medication question.', signal);
}

export function lookupEvidence(medicationName: string, signal?: AbortSignal): Promise<LookupResponse> {
  return requestLookup('/api/v1/safecite/evidence', { medication_name: medicationName, include_raw: false },
    'Please enter one medication name.', signal);
}

export async function extractImageText(
  imageBase64: string,
  mimeType: 'image/jpeg' | 'image/png',
  consent: boolean,
  signal?: AbortSignal,
): Promise<ImageExtractionResponse> {
  const response = await fetch('/api/v1/safecite/image', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ image_base64: imageBase64, mime_type: mimeType, consent }),
    signal,
  });
  if (!response.ok) {
    throw new Error(await responseErrorMessage(response, 'Invalid image request.', 'Could not read the medication package. Please retry with a clearer photo.', true));
  }
  const body: unknown = await response.json();
  if (!isObject(body) || typeof body.text !== 'string' || !body.text.trim() ||
      !Array.isArray(body.candidates) || !Array.isArray(body.warnings) ||
      body.candidates.some((candidate) => typeof candidate !== 'string' || candidate.length > 100) ||
      body.warnings.some((warning) => typeof warning !== 'string')) {
    throw new Error('SafeCite returned invalid image extraction details.');
  }
  return body as ImageExtractionResponse;
}

export async function fetchRawRecord(sourceType: 'recall' | 'label', sourceId: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const response = await fetch(`/api/v1/safecite/raw/${sourceType}/${encodeURIComponent(sourceId)}`, { signal });
  if (!response.ok) {
    throw new Error(await responseErrorMessage(response, 'Invalid FDA record request.', 'Could not load the raw FDA record. Please retry.'));
  }
  const body: unknown = await response.json();
  if (!isObject(body) || !isObject(body.raw)) throw new Error('SafeCite returned an invalid raw FDA record.');
  return body.raw;
}
