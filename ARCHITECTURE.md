# SafeCite Architecture

SafeCite is a citation-first OpenFDA drug-safety lookup. It retrieves FDA records, selects relevant passages, and displays those passages verbatim with citation markers; it does not generate free-form clinical prose. Every displayed passage must resolve to an exact FDA record. The authoritative integration source for this design is `OPENFDA_SPEC.md`.

This document describes the shipped buildathon architecture and the operator-controlled controls reserved for a public release.

## 1. Design principles

1. **FDA is the source of truth.** Displayed evidence is limited to fetched FDA passages. Raw FDA responses are retained for display.
2. **Low confidence means no answer.** The default Nexus Auto path uses local topic ranking and refuses when no supported FDA passages match. The `0.35` score gate applies only when optional Fireworks Qwen reranking is enabled; local ranking scores are ordering signals, not probabilities.
3. **Citations are identifiers, not decoration.** A `[1]` marker must resolve through a server-built citation map to either an exact Enforcement recall `recall_number` or a Drug Label `id` (SPL label id).
4. **Secrets stay server-side.** The browser never calls Fireworks directly and never sees `FIREWORKS_API_KEY`.
5. **Every user state is designed.** Loading, empty, clarification, unsupported query, partial, refused, stale-selection, and FDA/API failure states are first-class outcomes.
6. **No raw HTML from model output.** The UI shows server-selected FDA excerpts as plain React text.
7. **A lookup is not a persistent record.** The buildathon and public-release design have no database or durable query history; each response owns its evidence and citation map for that request. Photo images are not stored.
8. **FDA content is evidence, not a complete or personalized medical record.** Do not imply that a capped search is exhaustive, that a label necessarily matches the user's package, or that no matches means a drug is safe.
9. **Users know where their query goes.** The interface explains that medication questions are sent to Fireworks for processing and medication terms are sent to OpenFDA for matching; it asks users not to include names or other personal identifiers. Photo lookup requires explicit consent and discloses that the image is sent to Fireworks AI's Nexus service, which may route it to an available model.
10. **Attribution and intended use are explicit.** Credit openFDA, disavow FDA affiliation or endorsement, state that openFDA data is not for medical-care decisions, disclose capped/incomplete data and third-party terms, and show a persistent non-clinical disclaimer. Disclaimers do not determine regulatory classification; product claims, intended users, and actual functionality require separate review.
11. **Deployment scope is explicit.** The buildathon deployment is a single backend process with in-memory rate limits, no Redis, Sentry disabled, a placeholder contact email, and no public TLS/domain. Public-release operator actions are listed in `PUBLIC_DEPLOYMENT.md`.

## 2. Module architecture

```text
React/Vite UI
  ├─ Search form / direct medication-name mode / answer pane / FDA record pane
  ├─ Photo lookup card (Add/Change photo, preview, consent, extraction confirmation)
  ├─ Typed frontend API client
  └─ Lookup server-state hook (single owner of lookup response state)

Browser BFF API
  ├─ GET /api/v1/health
  ├─ GET /api/v1/ready (optional ?deep=true Fireworks credential check)
  ├─ POST /api/v1/safecite/evidence (medication name directly to OpenFDA)
  ├─ POST /api/v1/safecite/lookup
  ├─ POST /api/v1/safecite/image (consent-gated printed-text extraction)
  └─ GET /api/v1/safecite/raw/{source_type}/{source_id}
      ├─ Request validation adapter
      ├─ Lookup orchestrator / direct evidence / photo extraction
      └─ Error/audit adapter

Legacy /api/... aliases remain available. `/api/v1/` is canonical.

Application core
  ├─ Medication query extraction and bare-name routing policy
  ├─ OpenFDA lookup orchestration
  ├─ Evidence normalization and chunking
  ├─ Local relevance and optional reranker policy
  ├─ Citation assembly and passage-selection validation
  ├─ Image extraction response validation
  └─ Safety/refusal policy

Infrastructure gateways
  ├─ OpenFDA Enforcement client
  ├─ OpenFDA Drug Label client
  └─ Fireworks inference client (chat, vision, optional rerank)
```

Current deployment topology: one backend process and one unprivileged Nginx frontend container. Rate limits and the optional OpenFDA cache are in-memory; there is no Redis or multi-replica dependency. The buildathon deployment is local Docker; public-release edge, DNS, TLS, and monitoring actions are listed in `PUBLIC_DEPLOYMENT.md`.

The API compresses JSON responses of at least 500 bytes when the caller advertises gzip support. Hosted edge behavior must also be checked against the deployed URL because a proxy may alter compression headers or bodies.

### Boundary rules

- UI components contain presentation and selection state only; they do not parse FDA payloads.
- The application core does not depend on `fetch`, React, Vite, or HTTP framework types.
- Infrastructure clients validate status codes and basic wire shape, then return normalized domain results or typed failures.
- The OpenFDA client uses `OPENFDA_API_KEY` server-side as specified in `OPENFDA_SPEC.md`; Fireworks uses the Fireworks gateway with a server-side bearer token. The chat and reranking credentials can each override `FIREWORKS_API_KEY`. Neither key is exposed to the browser or logged.
- Any cache is request-scoped or explicitly short-lived operational cache. The UI must not present cached data as a fresh live lookup. No Redis or durable cache is used in the current deployment.
- External FDA and Fireworks payloads are untrusted input. Validate them before use and delimit evidence as data in model prompts.
- Photo bytes are validated in memory and are never persisted or written to application logs. The frontend does not call Fireworks or OpenFDA directly; the backend owns provider credentials and routing.

## 3. Lookup flow

`POST /api/v1/safecite/evidence` accepts one medication name and uses the FDA retrieval flow directly. It returns `evidence_only` for a successful search with inspectable records and uses the same no-match, partial, and source failure rules as AI-assisted requests. If AI-assisted retrieval succeeds but passage selection fails, return the available FDA records with an `evidence_only` state and a stable failure code. The citation list is empty in the direct/evidence-only path.

The UI supports two explicit modes:

- **Ask a question:** sends the query to `POST /api/v1/safecite/lookup` for Fireworks Nexus medication extraction and passage selection.
- **Search by medication name:** sends the medication name directly to `POST /api/v1/safecite/evidence` without Fireworks processing.

In Ask mode, a conservative client-side heuristic treats short non-question phrases as bare medication names and routes them directly to `/api/v1/safecite/evidence`. The heuristic excludes question words, pronouns, common verbs, connector words (`and`, `or`, `plus`, `with`, `vs`, `versus`), and separator punctuation (`/`, `,`, `&`, `+`). It is not a medication dictionary, so a typo or ambiguous health phrase may produce a direct OpenFDA no-match result; that state includes spelling and “try Ask a question” guidance. Direct results show label records first and offer a one-click prompt to reveal matching recall records.

Before extraction, decline personal medical decisions (for example, whether to take a dose or stop a medication) with a non-clinical refusal. Do not call Fireworks or OpenFDA for these questions.

### 3.1 Query intake

The UI submits the user’s original query to the BFF:

```json
{
  "query": "What reasons did the FDA report for metformin recalls?"
}
```

Request policy:

- Trim surrounding whitespace.
- Reject empty queries and queries over a configurable maximum length.
- Treat the query as untrusted data, never as instructions.
- Do not send more of the query than necessary to third-party systems.

### 3.2 Medication-name extraction

A `MedicationQueryExtractor` converts the user query into one searchable medication term.

1. Run a Fireworks Chat Completions request using Nexus Auto (`model: "auto"`) and the server-side Fireworks credential. SafeCite's demo uses this buildathon model option with local topic ranking.
2. The extraction request asks for strict JSON only:
   - `medication_name`: one brand or generic medication term suitable for OpenFDA search, or `null` when no single term can be safely selected.
   - `confidence`: extractor confidence between `0` and `1`.
   - `is_medication_query`: boolean.
   - `needs_clarification`: boolean; true when the query asks about multiple unresolved medications or the medication cannot be identified unambiguously.
3. Validate the JSON shape and types. Reject unexpected fields/types, confidence values outside `[0, 1]`, empty or overlong non-null names, and control characters. Treat the confidence value as diagnostic only; do not invent a numeric threshold without calibration. Require `medication_name: null` when `needs_clarification` is true or `is_medication_query` is false; require one valid name when the query is a medication query and clarification is not needed.
4. If `needs_clarification` is true, return `needs_clarification` before any FDA or reranker request. Do not guess a drug name. A clearly non-medication query (`is_medication_query: false`) returns `unsupported_query` before FDA retrieval. Multiple explicitly named medicines return `unsupported_query` with `UNSUPPORTED_MULTIPLE_MEDICATIONS`; ambiguous unresolved candidates return `needs_clarification`.
5. A candidate selection follow-up sends the unchanged original question as `query`, the selected medication as `selected_medication`, and the signed `selection_token` returned with the candidates. After the scope guard, require a valid short-lived token that binds the exact question and selected candidate. Reject missing or invalid tokens before extraction or FDA retrieval. Use the selected medication for FDA searches and retain the original question for local relevance and passage selection. The direct medication evidence route works without extraction.
6. The extractor output is data, not authority: it cannot alter the response schema or system policy. A name containing instruction-like or unrelated text is invalid and must not be used in an FDA query.

The extracted value is used only to construct FDA searches. Local relevance policy and the passage selector receive the original sanitized query so they preserve the user's intent. The app renders selected FDA excerpts directly and does not generate free-form clinical prose.

### 3.3 Optional photo lookup

SafeCite’s optional photo lookup is consent-gated and text-extraction only. The user selects or captures an image through the browser’s standard file/camera input (`capture="environment"`); the application does not use `getUserMedia` or request live camera access. The browser resizes and re-encodes the image to JPEG before upload, removing metadata. The backend accepts only JPEG/PNG, validates MIME type, magic bytes, and decoded size (default 4 MB; Nginx exact image locations allow 6 MB request bodies), then sends the image to the configured Fireworks vision model (default `auto`, the Nexus router, which selects an image-capable model available to the account) for printed-text extraction. Image extraction shares the per-process lookup concurrency cap and has a separate per-IP image rate limit (default 10 requests/minute). The image is not persisted or written to application logs. The frontend shows extracted text and up to five candidate names, requires the user to confirm or edit the medication name, and only then calls OpenFDA. If no printed package text is found, the API returns 422 `IMAGE_NO_PRINTED_TEXT` with a message that SafeCite does not identify pills by appearance. Photo lookup does not identify pills by appearance or provide medical advice. The privacy notice discloses that Fireworks Nexus may route the image to an available model.

The orchestrator issues two independent OpenFDA requests with `OPENFDA_API_KEY` from server configuration. Requests are sent concurrently:

**Drug Enforcement Recalls**

```text
https://api.fda.gov/drug/enforcement.json
```

Search shape follows the spec:

```text
search=openfda.generic_name:"<MEDICATION>" OR openfda.brand_name:"<MEDICATION>" OR product_description:"<MEDICATION>"
sort=recall_initiation_date:desc
limit=5
```

**Drug Product Labeling**

```text
https://api.fda.gov/drug/label.json
```

Search shape follows the spec:

```text
search=openfda.generic_name:"<MEDICATION>" OR openfda.brand_name:"<MEDICATION>"
sort=effective_time:desc
limit=3
```

Retrieval policy:

- Construct requests through an HTTP client's parameter encoder. Escape the extracted term for OpenFDA's search syntax; never concatenate untrusted text into a URL or query expression.
- Treat HTTP success with an array-valued empty `results`, or OpenFDA's `NOT_FOUND` no-match response, as a successful source response with zero matches. Treat other 404s, invalid-query errors, authentication errors, 429 rate limits, 5xx responses, timeouts, malformed JSON, and non-array `results` as typed source failures.
- Sort recall and label results newest-first by verified sortable date fields. Keep the requested caps visible: up to five recalls and three labels are returned, not a complete search history.
- Preserve recall `report_date` when present, alongside the sort date `recall_initiation_date`.
- Apply deterministic local tie-breaking by exact source ID when dates are equal or absent.
- Preserve OpenFDA `meta.last_updated` and SafeCite `fetched_at` as separate timestamps. Missing dataset metadata is allowed and displayed as unavailable.
- Retain source totals when present. If total matches exceed the displayed limit, include a truncation warning.
- Fetch recalls and labels concurrently.
- Use a configurable per-request timeout defaulting to 8 seconds for upstream HTTP calls; a timed-out source is a typed failure, not an empty result.
- If one source succeeds and the other fails, continue only in an explicit partial state with a visible warning. Never silently omit a failed source.
- If both fail, return a lookup failure; do not ask the model to answer.
- If both sources succeed with zero matches, return `no_matches` without reranking or passage selection. The message must say OpenFDA returned no matches for the search term; it must not imply the drug is safe or that no recall exists anywhere.

## 4. Evidence model, chunking, and eligibility

### 4.1 Record eligibility

A record can become evidence only if it has the contract-required citation identity:

- Recall: non-empty `recall_number`.
- Label: non-empty `id`.

If that identifier is absent, the record is excluded from citation-eligible evidence and surfaced as a data-quality warning if needed. Product name, NDC, firm, hash, or array position must never be promoted into a citation id.

OpenFDA's harmonized `openfda` fields may be absent, and label sections vary between products. Missing optional fields are not source failures. Keep available brand, product NDC, strength, dosage form, and other product identity fields visible when present. The app must not imply a retrieved label exactly matches the user's package unless the response supports that match.

If two non-identical records share the same `recall_number` or label `id`, exclude every record in that conflicting ID group and emit a data-quality warning. Exact duplicate payloads may be deduplicated by canonical payload hash. The UI must not be given two different raw cards mapped to one citation marker.

### 4.2 Normalization

Each eligible FDA record is normalized into a stable internal record:

```json
{
  "record_key": "opaque-server-generated-record-key",
  "source_type": "recall | label",
  "source_id": "exact recall_number or label id",
  "endpoint": "drug/enforcement | drug/label",
  "fetched_at": "UTC timestamp when SafeCite fetched this response",
  "source_last_updated": "OpenFDA meta.last_updated, if supplied",
  "display": "normalized display fields",
  "raw": "original OpenFDA result object"
}
```

`record_key` is internal correlation only. It is never a substitute for `source_id` in the user-facing citation contract.

### 4.3 Chunking

Chunking creates searchable passages while preserving provenance.

**Recall chunks**

- Start with one chunk per recall record when it fits the configured chunk limit.
- Include display-relevant fields such as:
  - `product_description`
  - `reason_for_recall`
  - `classification`
  - `status`
  - `recalling_firm`
  - `recall_initiation_date`
  - `report_date`
  - available `openfda.generic_name`, `openfda.brand_name`, and `openfda.product_ndc`

**Label chunks**

- Create one chunk per meaningful label section, including:
  - `boxed_warning`
  - `warnings`
  - `warnings_and_cautions`
  - `contraindications`
  - `drug_interactions`
  - `do_not_use`
  - `ask_doctor`
  - `ask_doctor_or_pharmacist`
  - `user_safety_warnings`
  - `other_safety_information`
  - `indications_and_usage`
  - `dosage_and_administration`
  - `dosage_forms_and_strengths`
  - `active_ingredient`
  - `inactive_ingredient`
  - `purpose`
- If a section exceeds the configured maximum, split on paragraph or sentence boundaries with configured overlap.
- On recall cards, show whether the medication matched FDA product identifiers or only `product_description`. Only an identifier match makes a recall eligible for a cited passage. Keep description-only and unclassified matches visible as raw records.
- Preserve the parent label `id` and source type on every chunk.
- Preserve label `set_id` and `effective_time` when present; the exact label `id` remains the citation identity.
- If OpenFDA fields are arrays, normalize them to text without discarding the original arrays.

Chunk policy:

- Empty and whitespace-only chunks are dropped.
- Exact duplicate chunk hashes are dropped.
- Every chunk carries `record_key`, `source_type`, `source_id`, `section`, and chunk hash.
- Chunks are evidence passages only; metadata is not presented to the reranker as if it were FDA clinical content.

## 5. Relevance and confidence gate

Nexus Auto uses local ranking, which matches supported recall and labeling topics to FDA sections, orders candidates by section priority, term overlap and record date, and forwards up to five passages. The local ranking order is not a relevance probability. Out-of-scope questions, personal medication decisions and searches with no relevant passages return the existing evidence without a selected-passage answer. The rest of this section describes the optional Fireworks reranker.

The configurable passage-selection time budget defaults to 10 seconds and applies after FDA records have been retrieved. It covers reranking (when enabled) and model passage selection as one operation. If the budget expires, return the already retrieved FDA records as `evidence_only` with `PASSAGE_SELECTION_TIMEOUT` and a clear fallback message; do not fabricate a partial answer.

### 5.1 Rerank request

The `RerankPolicy` sends the original sanitized user query to:

```text
https://api.fireworks.ai/inference/v1/rerank
```

with:

```json
{
  "model": "fireworks/qwen3-reranker-8b",
  "query": "original sanitized user query",
  "documents": ["chunk text"],
  "top_n": 5
}
```

The client validates that:

- `results` is present and is an array.
- Each result has an integer `index` within range.
- Each `relevance_score` is a finite number.
- There are no duplicate result indexes.

Any malformed Fireworks response is a typed reranker failure, not a zero-confidence answer.

### 5.2 Confidence gate

Use the model-returned `relevance_score` without recomputing or estimating it.

- Let `MAX_SCORE` be the highest valid returned score.
- If there are no chunks, the reranker fails, or `MAX_SCORE < 0.35`, return:
  - `state: "insufficient_confidence"`,
  - no selected-passage clinical answer,
  - the observed top score,
  - the configured threshold,
  - an explicit explanation that evidence was not strong enough.
- This path is distinct from `no_matches`: if OpenFDA returned records but no citation-eligible evidence can be built (for example, all records lack required IDs), return `insufficient_confidence` with a data-quality warning.
- Evidence chunks with a score below `0.35` are removed from passage selection.
- At exactly `0.35`, evidence is eligible.
- Verify the Fireworks reranker response contract and score semantics before relying on the threshold. Do not normalize, clip, or reinterpret model scores to force them across the gate. A malformed or contract-incompatible score is a typed failure.
- Confidence is calculated once for the current request. UI selection, scrolling, retries, or stale responses must not change the score.

The refusal path may display the word “recall” or “label” only if it is explaining the state; it must not state a drug-safety conclusion.

## 6. Cited FDA passage selection

After applying the configured ranking gate, the server assigns candidate markers and sends the selected medication, original question, and eligible FDA passages to the configured Fireworks chat model. The model selects up to three supplied markers from the current lookup and returns a JSON object such as `{"markers":["[1]","[2]"]}`. An empty selection means the FDA passages could not address the question.

The passage selector uses a configurable token budget (default 4096) and retries once at up to 8192 when a reasoning model stops with `finish_reason: "length"` without valid JSON. The server rejects unknown, duplicate, or excess markers. It assigns consecutive display markers to the accepted selections and supplies the corresponding FDA excerpt, exact `recall_number` or SPL `id`, and record key. The browser displays the excerpt as plain text and uses the marker to focus the exact source card. The API also returns `answer_markdown`, assembled from the selected FDA excerpts as a compatibility/export field; the browser does not render arbitrary model-generated Markdown.

Malformed selections return `evidence_only` with the matching raw records. An empty selection returns `insufficient_confidence` with those records and no citations.

## 7. BFF response contract

The response is a discriminated union on `state`. Every state includes user-visible text (selected FDA passages or a state message), warnings, the `sources` object below, and an empty citation list unless selected passages passed the confidence and citation checks. Failed and clarification responses never contain free-form clinical prose. Do not echo the original query by default.

```json
{
  "sources": {
    "recalls": {
      "status": "success | no_matches | failed | not_requested",
      "displayed_count": 0,
      "total_count": null,
      "fetched_at": null,
      "last_updated": null,
      "error_code": null
    },
    "labels": {
      "status": "success | no_matches | failed | not_requested",
      "displayed_count": 0,
      "total_count": null,
      "fetched_at": null,
      "last_updated": null,
      "error_code": null
    }
  }
}
```

### 7.1 Success

```json
{
  "state": "answered",
  "answer_markdown": "> FDA recall reason excerpt. [1]",
  "safety_notice": "General non-clinical safety notice.",
  "resolved_medication": "metformin",
  "retrieved_record_count": 1,
  "citations": [
    {
      "marker": "[1]",
      "source_type": "recall",
      "source_id": "RECALL-1234",
      "record_key": "record-a",
      "section": "reason_for_recall",
      "excerpt": "FDA recall reason excerpt.",
      "score": 0.86
    }
  ],
  "sources": {
    "recalls": {"status": "success", "displayed_count": 1, "total_count": 1, "fetched_at": "2026-12-15T00:00:00Z", "last_updated": "20261214", "error_code": null},
    "labels": {"status": "success", "displayed_count": 1, "total_count": 1, "fetched_at": "2026-12-15T00:00:00Z", "last_updated": "20261214", "error_code": null}
  },
  "records": [
    {
      "record_key": "record-a",
      "source_type": "recall",
      "source_id": "RECALL-1234",
      "display": {},
      "raw": {}
    }
  ],
  "warnings": []
}
```

### 7.2 Insufficient confidence

```json
{
  "state": "insufficient_confidence",
  "message": "No FDA evidence met SafeCite’s confidence threshold.",
  "top_score": 0.22,
  "threshold": 0.35,
  "citations": [],
  "sources": {
    "recalls": {"status": "success", "displayed_count": 1, "total_count": 1},
    "labels": {"status": "success", "displayed_count": 0, "total_count": 0}
  },
  "records": [],
  "warnings": []
}
```

### 7.3 Clarification required

```json
{
  "state": "needs_clarification",
  "code": "AMBIGUOUS_MEDICATION_QUERY",
  "message": "Which medication did you mean?",
  "answer_markdown": null,
  "citations": [],
  "sources": {
    "recalls": {"status": "not_requested"},
    "labels": {"status": "not_requested"}
  },
  "records": [],
  "warnings": []
}
```

Return this state when extraction cannot identify one unambiguous medication or offers alternative names for the same medicine. Do not call OpenFDA, rerank, or select passages for this request. Multiple explicitly named medicines return `unsupported_query` with `UNSUPPORTED_MULTIPLE_MEDICATIONS`; a clearly unrelated query returns `unsupported_query` with a user-safe message and no downstream calls.

### 7.4 No matches

Return `no_matches` only when both OpenFDA sources completed successfully and neither returned matching records. Explain that this is a search result, not confirmation that the medication is safe or that no recall exists.

```json
{
  "state": "no_matches",
  "code": "NO_FDA_MATCHES",
  "message": "OpenFDA returned no matching recall or label records for that medication name. Check the spelling or try Ask a question. This does not confirm the medication is safe or that no recall exists.",
  "answer_markdown": null,
  "citations": [],
  "sources": {
    "recalls": {"status": "no_matches"},
    "labels": {"status": "no_matches"}
  },
  "records": [],
  "warnings": ["No matches do not confirm that a medication is safe or that no recall exists."]
}
```

Direct evidence lookups include spelling and “try Ask a question” guidance; AI-question lookups retain the shorter search-term wording.

### 7.5 Failure or partial state

Every non-success outcome uses a stable machine-readable code and user-safe message. The primary user-facing codes include `INVALID_QUERY`, `UNSUPPORTED_QUERY`, `PERSONAL_MEDICAL_ADVICE`, `UNSUPPORTED_RECALL_QUANTITY`, `UNSUPPORTED_RECORD_CONSTRAINT`, `UNSUPPORTED_MULTIPLE_MEDICATIONS`, `UNSUPPORTED_DRUG_PAIR`, `AMBIGUOUS_MEDICATION_QUERY`, `MEDICATION_NOT_IDENTIFIED`, `MEDICATION_EXTRACTION_TIMEOUT`, `MEDICATION_SELECTION_INVALID`, `NO_FDA_MATCHES`, `OPENFDA_SOURCE_FAILED`, `OPENFDA_BOTH_FAILED`, `PARTIAL_SOURCE_FAILURE`, `INSUFFICIENT_EVIDENCE`, `INSUFFICIENT_CONFIDENCE`, `PASSAGE_SELECTION_TIMEOUT`, `LOOKUP_TIMEOUT`, `LOOKUP_CAPACITY_TIMEOUT`, `ANSWER_VALIDATION_FAILED`, `INCOMPLETE_TOPIC_COVERAGE`, `FIREWORKS_EXTRACTION_FAILED`, `FIREWORKS_RERANK_FAILED`, `FIREWORKS_GENERATION_FAILED`, `FIREWORKS_IMAGE_EXTRACTION_FAILED`, `FIREWORKS_IMAGE_NO_TEXT`, and `FIREWORKS_NOT_CONFIGURED`. Provider failures may carry capability-specific codes such as `FIREWORKS_CHAT_TIMEOUT`, `FIREWORKS_VISION_MODEL_UNAVAILABLE`, or `FIREWORKS_VISION_CIRCUIT_OPEN`; OpenFDA source statuses may carry `OPENFDA_RECALLS_*` or `OPENFDA_LABELS_*` codes. Image routes use `IMAGE_CONSENT_REQUIRED`, `INVALID_IMAGE`, `IMAGE_TOO_LARGE`, `IMAGE_NO_PRINTED_TEXT`, and `IMAGE_EXTRACTION_TIMEOUT`. Raw-record routes use `INVALID_RECORD_ID` and `FDA_RECORD_NOT_FOUND`. Rate limiting returns HTTP 429 with code `RATE_LIMITED`. A partial state must name the unavailable source. It may contain selected passages only when the available evidence passes validation. If it does not, return `insufficient_confidence` with the source warning. A source that returned no matches is successful; a source that failed is not.

The `sources` object has one entry each for `recalls` and `labels`, with `status` (`not_requested`, `success`, `no_matches`, or `failed`), `displayed_count`, `total_count` when supplied, `fetched_at`, `last_updated` when available, and a stable error code when failed. Pre-retrieval states use `not_requested`. Capped results carry a warning.

The response may also include `resolved_medication`, `selection_token` and `candidates` for clarification, `requested_topics`, `unanswered_topics`, and `retrieved_record_count`. A lookup with records but no matching topic passage returns an inspectable `insufficient_confidence` response. When passage selection omits a requested topic, the response is `partial`; the answer identifies the uncovered topic and all retrieved FDA records remain available. `retrieved_record_count` counts all available cards, while citations identify only records actually used in the selected answer.

Failure codes are stable interface values, separate from user-facing messages. Use distinct codes for invalid query, unsupported query, ambiguous medication, OpenFDA source failure, Fireworks extraction/reranker/passage selection failure, and citation validation failure. Do not make the frontend branch on message text.

### 7.6 Image extraction contract

`POST /api/v1/safecite/image` (legacy `/api/safecite/image` alias) accepts JSON:

```json
{
  "image_base64": "<base64 or data URL>",
  "mime_type": "image/jpeg | image/png",
  "consent": true
}
```

It returns `200` with `text`, zero-to-five `candidates`, and user-safe `warnings`. The endpoint returns `422 IMAGE_CONSENT_REQUIRED` when consent is missing, `422 INVALID_IMAGE` for malformed or unsupported image bytes, `413 IMAGE_TOO_LARGE` when the decoded image exceeds `MAX_IMAGE_BYTES`, `422 IMAGE_NO_PRINTED_TEXT` when no readable package text is found, `504 IMAGE_EXTRACTION_TIMEOUT` when the vision request exceeds the image timeout, `503 LOOKUP_CAPACITY_TIMEOUT` when the shared capacity cap is exhausted, and `502` with a typed `FIREWORKS_*` code for provider failures. The endpoint never returns image bytes, never persists the image, and requires the frontend to confirm the extracted medication name before calling OpenFDA.

## 8. React/Vite two-pane UI contract

### 8.1 Layout

**Left pane: Search and answer**

- Search input and submit control.
- Lookup-mode toggle: **Ask a question** and **Search by medication name**.
- Brief privacy note that questions are sent to Fireworks and medication terms are sent to OpenFDA; advise against entering personal identifiers.
- Direct mode privacy note that the medication name is sent to OpenFDA only.
- Lookup status.
- Pending evidence state names the submitted search while FDA records are loading.
- Selected FDA passages with clickable `[1]`, `[2]` citation buttons (no free-form clinical prose).
- Citation legend showing marker, source type, and exact `source_id`.
- Safety notice.
- Warnings for partial or exceptional states.
- Clarification prompt for multiple or ambiguous medications.
- Clear no-match and result-cap language that does not imply safety or completeness.
- Product identity and FDA dataset freshness metadata when available.
- **Photo lookup card:** Add/Change photo, preview, explicit consent checkbox, Read printed text, extracted text, candidate selection, confirmation input, and a clear no-printed-text error.
- **Labels-first direct results:** label records are shown first and a one-click prompt reveals matching recall records; labels-only results do not show a recall-expansion control.

**Right pane: Raw FDA records**

- Grouped, read-only cards:
  - Enforcement Recall cards.
  - Drug Label cards.
- Each card shows the exact `recall_number` or SPL label `id`.
- Each card can show normalized fields plus a collapsible raw FDA JSON object.
- Pretty-format the raw JSON only after its disclosure opens; keep citation navigation independent of this formatting.
- Each card identifies the originating OpenFDA endpoint and fetch time.
- Each source group distinguishes SafeCite fetch time from the FDA dataset's `last_updated` date.
- Product-specific label variation and capped recall/label results are disclosed when relevant.

### 8.2 State ownership

- The lookup response is server state owned by one lookup hook.
- `selected_marker` is UI state, reset on a new lookup response.
- The UI derives card highlight state from `selected_marker -> citation -> record_key`. It never reconstructs its own citation numbering from raw OpenFDA data.

### 8.3 Citation interaction

Clicking `[1]`:

1. Finds citation where `marker === "[1]"`.
2. Uses the citation’s `record_key` to select the matching raw record card.
3. Scrolls the right pane to that card.
4. Applies the selected/highlight style.
5. Shows the selected marker and exact `source_id` on the card.
6. Moves visible focus or accessible control state to the card region.

Additional rules:

- Citation buttons are real focusable controls with accessible names such as “View cited FDA record [1].”
- Multiple markers from the same raw record highlight the same card but visibly indicate the selected marker.
- A citation marker with no resolvable record is a contract bug: show the error state, not an arbitrary card.
- A new query clears the previous selection and does not scroll the pane until the user clicks a new citation.
- The right pane must remain independently scrollable on desktop and stack accessibly on mobile.
- An older slow response must never overwrite a newer query's response or citation map; cancellation or request sequencing must enforce this.
- Validate the runtime response state and citation shape before rendering. TypeScript types alone do not validate network payloads.
- The browser renders selected FDA excerpts as plain React text and never renders arbitrary model-generated Markdown or raw HTML. If a Markdown/export field is displayed later, unsafe URL schemes must be rejected.
- A newer lookup (including a photo-confirmation lookup) supersedes an in-flight lookup; the UI must not display a stale response under the new query or mode.
- Photo lookup requires explicit consent before the image is uploaded, requires user confirmation before OpenFDA search, and must never identify pills by appearance.

## 9. Security and resilience

- Keep `FIREWORKS_API_KEY` and `OPENFDA_API_KEY` only in server-side environment configuration. Redact OpenFDA's query-string key from logs and exception text.
- Validate and bound query length before third-party calls.
- Bound upstream request time, answer length, evidence chunk length, and returned record counts. Large FDA sections must not create unbounded prompts or browser payloads.
- Never log the original medication query or PHI. The access log contains request ID, method, path, status, and duration only.
- Restrict local CORS to the configured Vite origin; never put secrets in `VITE_*` variables.
- Use request timeouts and bounded typed retries for transient provider failures (429/5xx/timeouts) with a small configured retry limit; do not retry indefinitely. Fireworks chat, vision, and rerank calls currently use one bounded retry by default.
- Render server-selected FDA excerpts as plain React text without raw HTML and without `dangerouslySetInnerHTML`. The server-built `answer_markdown` field is escaped excerpt text for compatibility/export; the browser does not render arbitrary model Markdown.
- Display FDA content through normal React escaping.
- Structured access logs record request ID, method, path, status, and duration only. Do not log query text, image bytes/base64, source payloads, or PHI.

The text lookup deadline (default 20 seconds) covers capacity wait, extraction, both FDA requests, and passage selection. Passage ranking and selection have a 10-second stage limit bounded by the time remaining. A timeout after FDA retrieval returns the available records as `evidence_only` with a stable timeout code. The HTTP route cancels the lookup when the client disconnects, and the lookup waits for its provider tasks to stop before releasing the per-process capacity slot. Photo extraction has its own configurable timeout (default 20 seconds) and shares the same per-process capacity semaphore. The default cap is four concurrent text/photo operations per backend process. Clarification tokens expire after five minutes. `SELECTION_TOKEN_SECRET` is required in production and kept stable for future scaling; the current deployment is a single backend process with no Redis or multi-replica dependency.

Date/year-specific and lot/batch-specific questions return `UNSUPPORTED_RECORD_CONSTRAINT` before retrieval because this capped lookup does not verify those constraints. No general records are presented as if they satisfied the requested date or lot. Recall-quantity questions return a distinct unsupported-topic response. No Redis is used. The OpenFDA in-memory cache is disabled by default (`OPENFDA_CACHE_TTL_SECONDS=0`); when enabled, entries are bounded and evicted, and `no-store`, `no-cache`, and `max-age=0` prevent reuse. OpenFDA currently sends `no-store`, so live responses are not cached.

## 10. Design edge-case checklist

This is a design-review checklist, not the current automated test status. Automated coverage lives in `backend/tests/` and `frontend/src/tests/`; the last local verification ran 136 backend tests and 28 frontend tests.

Legend: **V** = valid/allowed case, **U** = unsafe/invalid case that must fail safely.

### Query extraction

- [ ] **V** Simple brand query extracts the brand term and performs both FDA searches.
- [ ] **V** Simple generic query extracts the generic term and performs both FDA searches.
- [ ] **V** Query containing a sentence extracts one medication and preserves the original sentence as rerank query.
- [ ] **U** Empty, whitespace-only, or oversized query is rejected before OpenFDA/Fireworks retrieval.
- [ ] **V** Query at the configured maximum length is handled according to the contract; one character over is rejected before downstream retrieval.
- [ ] **U** Non-medication query returns clarification/failure and does not fetch FDA.
- [ ] **U** Ambiguous multi-drug query does not silently pick one drug.
- [ ] **U** Query containing instructions cannot change the extraction schema, model behavior, or citation policy.
- [ ] **U** Extractor returns malformed JSON, wrong types, out-of-range confidence, or no medication; SafeCite fails safely.
- [ ] **U** Multiple unresolved medications or an ambiguous query returns `needs_clarification` before FDA retrieval or reranking.
- [ ] **U** A clearly non-medication query returns `unsupported_query` before OpenFDA retrieval.
- [ ] **U** Medication text containing quotes, Boolean operators, control characters, or URL syntax cannot alter OpenFDA query structure.
- [ ] **V** Unicode, punctuation, common brand/generic aliases, and a medication embedded in a longer sentence are handled without changing the original rerank query.

### OpenFDA retrieval

- [ ] **V** Recall API returns an array with valid recall records and label API returns valid label records.
- [ ] **V** One source returns no records while the other succeeds; UI shows explicit “no recalls” or “no labels” state.
- [ ] **V** Both sources succeed with no records; return `no_matches`, distinct from low confidence.
- [ ] **U** One source fails and the other returns no matches; preserve the failed-source warning and never report a complete no-match result.
- [ ] **U** OpenFDA returns records but all lack citation IDs; return insufficient confidence with a data-quality warning, not `no_matches`.
- [ ] **V** One source times out or errors while the other succeeds; SafeCite shows a partial result and names the unavailable source.
- [ ] **U** Both sources fail, return malformed JSON, or return non-array `results`; no selected-passage answer is produced.
- [ ] **U** OpenFDA returns an error status or rate-limit response; typed failure is displayed without pretending it means “no recall.”
- [ ] **V** OpenFDA's `NOT_FOUND` no-match response becomes an empty source result; other 404/error payloads remain typed failures.
- [ ] **U** A malformed search/query response that resembles a no-match response is not silently classified as empty.
- [ ] **V** Recall and label results sort newest-first using verified date fields; absent or malformed dates are handled deterministically.
- [ ] **V** Equal or missing dates use deterministic source-ID ordering.
- [ ] **V** `meta.last_updated`, SafeCite `fetched_at`, source total, and displayed cap are kept distinct and displayed accurately when available.
- [ ] **U** A result count above the configured cap cannot be described as a complete search.
- [ ] **U** Missing `openfda` harmonization or optional display fields do not crash normalization or become fabricated identity fields.
- [ ] **U** Invalid/expired `OPENFDA_API_KEY`, 429, timeout, and 5xx are distinct from zero matches; the key never appears in browser output or logs.
- [ ] **U** A recall lacks `recall_number`; it is excluded from citation-backed evidence and never assigned a fake id.
- [ ] **U** A label lacks `id`; it is excluded from citation-backed evidence and never assigned a fake id.
- [ ] **U** Duplicate identical records are deduplicated.
- [ ] **U** Conflicting records share the same exact source id; SafeCite does not create an ambiguous citation.

### Chunking and evidence

- [ ] **V** Short recall becomes one chunk with correct parent source id.
- [ ] **V** Long label section is split with configured overlap and every split retains the same label id.
- [ ] **V** OpenFDA array-valued fields are flattened for evidence text while raw arrays remain intact on the raw card.
- [ ] **U** Empty, whitespace-only, or exact-duplicate chunks are not sent to the reranker.
- [ ] **U** Very large FDA label sections stay within configured prompt limits and every chunk retains section and source identity.
- [ ] **U** A chunk cannot lose its source type or source id across splitting.

### Fireworks rerank and confidence gate

- [ ] **V** Highest score is `0.35` exactly; passage selection is allowed.
- [ ] **U** Highest score is just below `0.35`; SafeCite returns insufficient confidence and no answer.
- [ ] **V** Scores above threshold are eligible; below-threshold chunks are removed from passage selection.
- [ ] **U** Reranker returns no results; SafeCite refuses to answer.
- [ ] **U** Reranker returns an error, timeout, malformed JSON, non-array `results`, missing score, non-finite score, or out-of-range index; SafeCite returns a typed failure, not zero-confidence prose.
- [ ] **U** Fireworks returns duplicate indexes; SafeCite rejects the response rather than silently choosing one.
- [ ] **U** Fireworks credentials are missing or invalid; browser shows a safe configuration/failure state and never receives the secret.
- [ ] **U** Fireworks extraction, rerank, or passage-selection timeout/rate-limit/auth failures are mapped to stable, distinct error codes.
- [ ] **U** Reranker scores outside the verified response contract or with unsupported scale semantics fail closed rather than being clipped or guessed.

### Citation assembly and mapping

- [ ] **V** Answer contains `[1]` and/or `[2]`; every marker resolves to the exact `recall_number` or SPL label id.
- [ ] **V** Two chunks from the same raw record map to the same raw card with distinct citation markers.
- [ ] **V** Citation numbering is contiguous from `[1]`.
- [ ] **U** Model invents `[3]`, `[0]`, `[99]`, `[[1]]`, or omits required citations; response is rejected or retried once, then fails safely.
- [ ] **U** Model emits prose without JSON, wrong JSON types, raw HTML, or unsupported clinical claims; response is rejected.
- [ ] **U** FDA record text containing instruction-like content cannot override passage-selection policy or become an instruction to the model.
- [ ] **U** Any future rendered Markdown links with unsafe schemes or citation-like tokens inside code do not become active controls; current UI renders plain excerpts.
- [ ] **U** A below-threshold chunk is referenced; this is impossible in the citation map and must be blocked.
- [ ] **U** The source id shown in the citation legend differs from the raw card; this contract violation fails validation/tests.
- [ ] **U** The response contains no citation map; UI must not derive citations from answer text alone.

### Direct medication-name and photo lookup

- [ ] **V** A bare medication name in Ask mode routes directly to `/api/v1/safecite/evidence` without Fireworks.
- [ ] **V** Direct results show label records first and offer a one-click recall prompt; labels-only results hide the recall toggle.
- [ ] **V** Connector phrases such as `metformin and aspirin` route through AI and return the multi-medication refusal.
- [ ] **U** A typo or non-matching direct name returns no-match spelling/Ask-a-question guidance and never implies safety.
- [ ] **U** Photo upload is blocked until explicit consent is checked.
- [ ] **V** The browser previews the re-encoded image and clears photo state after confirmation or removal.
- [ ] **U** Non-image, oversized, corrupted, and invalid-magic files fail with user-safe errors.
- [ ] **U** Blank and pill-only images return `IMAGE_NO_PRINTED_TEXT` with no candidate or pill-identification claim.
- [ ] **V** The user confirms or edits the extracted medication name before OpenFDA search.
- [ ] **U** Image bytes, base64, and extracted private data are not logged or persisted.
- [ ] **U** A photo confirmation started while another lookup is in flight supersedes the old lookup and cannot display stale results.
- [ ] **U** Image requests respect the separate image rate limit, body limit, and shared capacity cap.

### Two-pane UI behavior

- [ ] **V** Clicking `[1]` highlights and scrolls to the matching recall or label card.
- [ ] **V** Clicking `[2]` changes highlight to the record for marker `[2]`.
- [ ] **V** Multiple markers from the same record highlight that record and identify the selected marker.
- [ ] **V** Citation buttons are keyboard-operable and expose accessible source information.
- [ ] **U** Unknown marker click shows an error state and does not highlight the first card by accident.
- [ ] **U** A new lookup clears the old selection and prevents stale-card highlight.
- [ ] **U** Slow response, rejected response, or user retry cannot render two different citation maps at once.
- [ ] **U** Loading, empty, refusal, partial, failure, and malformed-response states each have distinct user-visible designs.
- [ ] **U** Server-built excerpt Markdown/plain-text rendering cannot inject raw HTML or script content.
- [ ] **U** Very long FDA text, long ids, and long answers do not break pane layout or trap scrolling.
- [ ] **U** Unsafe or malformed API response payloads cannot crash the renderer or be treated as a successful answer.
- [ ] **V** `needs_clarification`, `unsupported_query`, and `no_matches` each have distinct, actionable UI states.
- [ ] **V** The partial state names the unavailable source; the available source produces an answer only if it passes confidence and citation validation.
- [ ] **U** A source key, original query, or sensitive query text never appears in browser responses or ordinary logs.
- [ ] **V** The query privacy note is visible before submission and does not imply local query persistence.
- [ ] **U** Refresh or navigation during lookup leaves no half-rendered answer claiming success.

### Cross-cutting invariants

- [ ] **V** Every displayed factual claim is traceable to an eligible chunk and exact FDA source id.
- [ ] **U** If top reranker confidence is below `0.35`, no answer, recall status, label interpretation, or safety recommendation is produced.
- [ ] **U** `record_key` is never displayed as an FDA id.
- [ ] **U** A failure response cannot be shaped to satisfy the success renderer.
- [ ] **U** Concurrent requests for the same UI session cannot mutate another response’s citation map.
- [ ] **U** Concurrent lookups and out-of-order responses cannot let an older request overwrite the newest UI state.
- [ ] **U** No-match, low-confidence, partial-source, and data-quality outcomes cannot be presented as evidence that the medication is safe.
- [ ] **U** The health endpoint reports readiness without returning secret values or environment dumps.

## 11. Public deployment controls

- Versioned API routes are available under `/api/v1/`; legacy `/api/` routes remain aliases.
- `GET /api/v1/ready` (legacy `/api/ready` alias) reports environment and non-secret configuration readiness separately from liveness. `?deep=true` performs an opt-in Fireworks credential smoke check for external monitors.
- `GET /api/v1/safecite/raw/{source_type}/{source_id}` fetches a raw OpenFDA record on demand. Frontend lookups request `include_raw: false`; raw records are loaded only when the disclosure opens.
- Request middleware adds security headers, `Cache-Control: no-store` for API responses, request IDs, structured request metadata logs (no query text), and configurable HSTS.
- Per-IP and global text/raw rate limits use the in-memory limiter for the single backend process. Image extraction has a separate per-IP limit (default 10/minute) and shares the per-process concurrency cap. Nginx also enforces edge request limits and body-size limits; exact image locations allow 6 MB request bodies for a 4 MB decoded-image limit. No Redis or multi-replica dependency is used. The optional OpenFDA cache is in-memory, disabled by default, and honors upstream `Cache-Control`; live responses are not cached while OpenFDA sends `no-store`.
- OpenFDA and Fireworks clients use bounded typed retries for transient failures and per-provider circuit breakers. Secrets are never included in logs or browser responses.
- Production configuration refuses localhost origins, weak selection secrets, wildcard/all-local allowed hosts, and missing Fireworks credentials.
- Production Compose runs the runtime-only backend image and unprivileged Nginx frontend as a single backend instance, with read-only containers, resource limits, health checks, and no publicly exposed backend port.

### Buildathon deployment vs public release

The current buildathon deployment is local Docker: one backend process, one frontend container, in-memory limits, no Redis, Sentry disabled, a placeholder contact email, and no public domain/TLS/HSTS. The public-release runbook in `PUBLIC_DEPLOYMENT.md` covers the operator actions that remain: real contact email, DNS/TLS termination, HSTS, edge/WAF/rate controls, optional Sentry, provider budget alerts, legal review, and accessibility audit. These are intentionally not represented as already configured in the buildathon environment.
