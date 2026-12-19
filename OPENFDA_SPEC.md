# OpenFDA & Fireworks Inference Reference Spec

## 1. OpenFDA Drug REST Endpoints

SafeCite supports an optional free OpenFDA API key configured on the backend as `OPENFDA_API_KEY`. When set, the key is sent as the `api_key` query parameter and must never be returned to the browser or written to logs. Live lookups can use the documented unauthenticated quota for local testing. Keep any key in the local server `.env`; do not use a `VITE_` variable.

- **Drug Recall Enforcement API:**
  `https://api.fda.gov/drug/enforcement.json?api_key=<KEY>&search=openfda.generic_name:"<DRUG>" OR openfda.brand_name:"<DRUG>" OR product_description:"<DRUG>"&sort=recall_initiation_date:desc&limit=5`
  - Top-level JSON key: `results`
  - Key fields: `recall_number`, `classification` ("Class I", "Class II", "Class III"), `status` ("Ongoing", "Terminated", "Completed"), `product_description`, `reason_for_recall`, `recalling_firm`, `recall_initiation_date`, `report_date`, `openfda.generic_name`, `openfda.brand_name`, `openfda.product_ndc`
  - Sort newest-first using the verified sortable date field. Show that the displayed set is capped at five records; this is not an exhaustive recall history.
  - Display whether the medication matched the product identifier fields (`openfda.generic_name` / `brand_name`) or recall `product_description`. Cite only identifier matches and keep other records available for inspection.

- **Drug Product Labeling API:**
  `https://api.fda.gov/drug/label.json?api_key=<KEY>&search=openfda.generic_name:"<DRUG>" OR openfda.brand_name:"<DRUG>"&sort=effective_time:desc&limit=3`
  - Top-level JSON key: `results`
  - Key fields: `id`, `set_id`, `effective_time`, `openfda.brand_name`, `openfda.generic_name`, `openfda.product_ndc`, `boxed_warning`, `warnings`, `warnings_and_cautions`, `contraindications`, `drug_interactions`, `pregnancy`, `pregnancy_or_breast_feeding`, `adverse_reactions`, `do_not_use`, `ask_doctor`, `ask_doctor_or_pharmacist`, `user_safety_warnings`, and `other_safety_information`. The available safety sections vary by label.
  - Sort newest-first using the verified sortable date field. Show that only up to three labels are displayed and that labeling can differ by product, strength, and dosage form.

### OpenFDA response handling

- Build requests with an HTTP client's parameter encoder; never concatenate untrusted medication text into a URL or OpenFDA query expression.
- Build OpenFDA boolean expressions with literal spaces around `OR` in the parameter value; do not pre-encode the operator as `+OR+` (the parameter encoder will encode spaces correctly).
- A successful response with an array-valued `results` is a successful source response, including an empty array.
- OpenFDA may represent a valid search with no matches as HTTP 404 with `error.code: "NOT_FOUND"` and a no-matches message. Normalize that specific response to a successful empty result. Do not treat all 404 responses as empty: unexpected codes, invalid query errors, authentication errors, rate limits, timeouts, malformed JSON, and malformed `results` are typed source failures.
- Preserve `meta.last_updated` separately from SafeCite's request `fetched_at`. The former describes the FDA dataset update; the latter describes when SafeCite fetched it.
- Preserve source result totals when supplied and mark displayed results as capped when the total exceeds the requested limit.
- Use `https://api.fda.gov` only. Redact `api_key` from request logs, exceptions, traces, and error responses.
- Clarification follow-up requests carry the unchanged original question in `query`, the chosen medication in `selected_medication`, and the required signed `selection_token`. After the scope guard, validate the token's exact question, offered candidate, and expiration before FDA retrieval. The default lifetime is five minutes. A corrected or unverified medication name requires explicit confirmation. Use the selected medication for FDA retrieval and the original query to rank and select passages.

SafeCite applies an overall lookup deadline (default 20 seconds) across admission wait, extraction, FDA retrieval, and passage selection, plus a passage-selection stage limit (default 6 seconds). Parallel FDA requests share the remaining overall time budget; if only one source finishes, preserve its records and report the other source's timeout as a typed partial failure. Passage-selection timeout after retrieval returns available FDA records without an answer. A per-process concurrency cap defaults to four. The optional in-memory FDA cache is disabled by default; if enabled, it has a fixed capacity and expiration, evicts expired/old entries, and does not reuse responses marked `no-store`, `no-cache`, or `max-age=0`.

Queries constrained to a specific year/date or lot/batch are unsupported until SafeCite can verify those constraints against source fields. Do not answer such a query with general medication records. A question asking how many units were recalled is also unsupported when the result set cannot substantiate the quantity.

## 2. Fireworks Serverless Inference (`https://api.fireworks.ai/inference/v1`)
Use the shared server-side `FIREWORKS_API_KEY`, with `FIREWORKS_CHAT_API_KEY` and `FIREWORKS_RERANK_API_KEY` as per-operation overrides. The request uses the corresponding bearer token. `FIREWORKS_CHAT_MODEL` and `FIREWORKS_RERANK_MODEL` can select explicitly configured model IDs.

- **Embeddings (`POST /embeddings`):**
  - `model`: `"fireworks/qwen3-embedding-8b"`
  - `input`: string or list of strings
- **Reranker (`POST /rerank`):**
  - `model`: `"fireworks/qwen3-reranker-8b"`
  - `query`: string
  - `documents`: list of strings
  - `top_n`: integer (e.g. `5`)
  - Returns `results` with `index` and `relevance_score`
- **Chat Completions (`POST /chat/completions`):**
  - `model`: `"auto"` for Nexus Auto, or an explicitly configured accessible chat model
  - `messages`: standard OpenAI format
  - For evidence selection, returns a JSON object with a `markers` array. SafeCite displays the corresponding FDA text.

Nexus Auto uses local ranking when `RANKING_BACKEND=auto` and the chat model is `auto`. This path does not call the Fireworks rerank endpoint.
