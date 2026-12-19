# SafeCite

SafeCite is an independent, citation-first lookup for public openFDA drug enforcement recalls and structured product labeling (SPL). It retrieves FDA records, ranks relevant passages, and uses Fireworks Nexus Auto to select which passages to include. SafeCite displays the selected FDA text verbatim, with citation markers that open the exact recall number or SPL label ID.

SafeCite is an informational research tool, not medical advice. A capped search with no matches does not establish that a medication is safe or that no recall exists. Labels can vary by product, strength, and dosage form.

## Buildathon submission summary

**Who it is for:** patients, caregivers, and pharmacists who need traceable FDA recall and labeling information.

**Problem:** recall and labeling details are spread across openFDA records, and free-form AI summaries are difficult to verify.

**Approach:** SafeCite retrieves public openFDA recall and label records, ranks relevant passages locally, uses Fireworks Nexus Auto to extract medication intent and select supplied FDA passages, and displays verbatim excerpts with exact citations. Optional consent-gated photo lookup extracts printed package text and requires user confirmation before an openFDA search.

**Submission description (153 characters):**

> SafeCite helps patients and pharmacists trace recalls and label warnings to cited openFDA records with Fireworks Nexus extraction and photo label lookup.

**Technologies used:**

- Coding agent: Codex
- Fireworks Nexus Auto for medication extraction, passage selection, and printed-text image extraction
- Optional Qwen3 Reranker 8B integration
- openFDA API (public data)
- Python 3.12, FastAPI, Pydantic, httpx
- React, TypeScript, Vite, Nginx
- Docker Compose, GitHub Actions, pytest, Vitest

**Paid API:** Fireworks API is the paid inference API; openFDA is a free public API.

**How Fireworks Nexus was used:** SafeCite uses Nexus Auto as its model layer. Nexus extracts medication intent from user questions and selects the most relevant supplied FDA passages. The backend constructs the response only from those verbatim passages and attaches exact openFDA citations. Photo lookup uses the same Nexus router with an image-capable model to extract printed package text after explicit consent and user confirmation. Local ranking handles recall/label topic selection so the app works without a separate reranker credential. No free-form clinical prose is generated.

Nexus account ID, usage/savings screenshots, and social profiles are submitted through the buildathon form, not committed to this public repository.

## Stack and data flow

- **Backend:** Python 3.12, FastAPI, Pydantic, httpx, in-memory rate limiting for the single backend instance. Sentry is disabled in the buildathon deployment and optional for a public release.
- **Frontend:** TypeScript, React, Vite build served by Nginx, self-hosted fonts, strict CSP.
- **External data:** openFDA `/drug/enforcement.json` and `/drug/label.json` live endpoints. Optional `OPENFDA_API_KEY` stays on the backend.
- **Inference:** Fireworks Nexus Auto for medication extraction and passage selection. Local ranking supports Nexus accounts without a reranking entitlement. Qwen3 Reranker 8B remains an optional integration.
- **Persistence:** No application database and no query history. openFDA response caching is in-memory, configurable, bounded, and honors `no-store`, `no-cache`, and `max-age`. openFDA currently sends `no-store`, so live responses are not cached. The single backend instance uses in-memory rate limits; Nginx adds edge rate limits. No Redis or multi-replica dependency is used.
- **API:** Versioned routes under `/api/v1/`: `GET /api/v1/health`, `GET /api/v1/ready` (add `?deep=true` for an opt-in Fireworks credential check), `POST /api/v1/safecite/evidence`, `POST /api/v1/safecite/lookup`, `POST /api/v1/safecite/image`, and `GET /api/v1/safecite/raw/{source_type}/{source_id}`. Legacy `/api/...` aliases remain available. API lookups omit full raw records by default (`include_raw: true` opts in); the frontend fetches raw records lazily through the raw-record endpoint on disclosure.

## Run locally

1. Install Python 3.12 and Node.js 24 (the same Node major version used by the Docker image).
2. Copy `.env.example` to `.env`. Choose **Search by medication name** for direct FDA lookup without a Fireworks credential. `OPENFDA_API_KEY` is optional and remains server-side.
3. Start both services:

   ```sh
   ./run.sh
   ```

4. Open [http://localhost:5173](http://localhost:5173). The API health check is at [http://localhost:8000/api/health](http://localhost:8000/api/health).

The backend installs into a project-local `.venv`; npm dependencies stay in `frontend/node_modules`. Press Ctrl+C to stop both services.

## Run locally with Docker

With Docker Desktop running and `.env` configured, build and start both containers:

```sh
docker compose up --build -d
```

Open [http://localhost:5173](http://localhost:5173). The stack includes a backend test image and an Nginx frontend serving the built bundle with security headers, gzip, caching, and `/api` proxying. Both local and production Compose use the in-memory rate limiter for the single backend instance; Nginx adds edge rate limits. Only the backend receives `.env` values. Stop the stack with `docker compose down`.

Run the automated suites in the running containers:

```sh
docker compose exec backend python -m pytest -q
docker compose run --rm frontend-test
docker compose run --rm frontend-test npm run build
```

## Public deployment

For a public deployment, use the hardened Compose file and follow the full checklist in [PUBLIC_DEPLOYMENT.md](./PUBLIC_DEPLOYMENT.md):

```sh
cp .env.production.example .env.production
# Fill in production secrets and public hostname, then:
docker compose --env-file .env.production -f docker-compose.prod.yml up --build -d
```

The production Compose file uses the runtime-only backend image, an unprivileged Nginx container, read-only filesystems, resource limits, health checks, and required production configuration validation. Put HTTPS termination, HSTS, WAF/DDoS protection, and provider budget alerts in front of the stack.

## Fireworks configuration

For Nexus Auto, set `FIREWORKS_API_KEY` to your Nexus key and keep `FIREWORKS_CHAT_MODEL=auto` and `RANKING_BACKEND=auto` as shown in `.env.example`. This mode ranks FDA passages inside SafeCite and uses Nexus chat for medication extraction and passage selection. It requires no reranker credential.

Photo lookup uses `FIREWORKS_VISION_MODEL` (default `auto`, the Fireworks Nexus router) for printed-package text extraction. Nexus routes the request to an image-capable model available to the configured account; set a direct vision model only when that account has access to it. Photo lookup requires explicit consent, sends the image to Fireworks AI's Nexus service for in-memory processing, and does not store the image. The frontend downsizes and re-encodes the photo before upload, and image extraction shares the per-process lookup concurrency cap.

To use Qwen3 instead, set `RANKING_BACKEND=fireworks` and use a credential that can call `/rerank`. `FIREWORKS_CHAT_API_KEY` and `FIREWORKS_RERANK_API_KEY` can override the shared key per operation. `RERANK_THRESHOLD` applies only to Qwen scores. Local mode refuses questions outside the supported recall and labeling topics or questions with no matching FDA passages.

The demo default is Nexus Auto with local topic ranking. The `0.35` threshold applies only to optional Qwen reranking. Extraction, FDA retrieval, and passage selection share a configurable 20-second lookup deadline, and passage selection has a 10-second stage limit (with a configurable token budget and one retry if a reasoning model hits the limit). A per-process concurrency cap defaults to four. Cancelling a lookup closes the request and cancels outstanding work on the backend. Clarification follow-ups require a valid signed token. Set `SELECTION_TOKEN_SECRET` to a stable random value (required in production and kept stable for future scaling; the current deployment is a single backend process with no Redis).

Cited recall passages require the medication to match the FDA generic or brand name. Description-only matches remain visible for source inspection. SafeCite supports general single-medication label questions, including dosage, indications, pregnancy, and interaction passages. It looks up one medication at a time and does not verify specific drug pairs, recall numbers, dates, lots, strengths, or packages.

If chat is unavailable, use **Search by medication name** to retrieve records directly. When passage selection fails, SafeCite keeps the available records and explains why no selection is shown. The health endpoint checks that the backend process is running.

A bare medication name such as `acetaminophen` is routed through the direct openFDA path even when the **Ask a question** mode is selected. SafeCite shows label records first and offers a one-click prompt to reveal matching recall records.

## Demo queries

- “Show one FDA labeling warning and one FDA recall reason for metformin.” Open the citations to inspect the exact label and recall records.
- “How much does metformin cost according to its FDA label?” SafeCite refuses before calling Fireworks or openFDA because pricing is outside the lookup scope.
- “Any recall for metformin lot 12345?” SafeCite declines because it cannot verify lot-specific results.
- “Any recall from 2023 for metformin?” SafeCite declines date-specific questions instead of using general capped records as an answer.
- “Was valsartan recalled?”
- “Check amoxicillin labeling”
- Ask about two medicines in one query to see the multi-medication refusal path.

## Fireworks Ultra-fast Buildathon

SafeCite helps people who need to trace a drug recall or label warning back to the published record. Built with Codex and Fireworks Nexus, it uses Nexus Auto to identify the medication and select relevant FDA passages. The app ranks passages locally, and every displayed citation opens the exact record that supplied the excerpt.

The demo uses public openFDA data. Results are capped at five recalls and three labels per lookup, so they may omit records or details for a specific product. SafeCite is for informational research and source inspection.

The buildathon deployment is a local/single-instance configuration: one backend process, in-memory rate limits, no Redis, Sentry disabled, a placeholder contact email, and no public TLS/domain. Public-release operator actions are listed in `PUBLIC_DEPLOYMENT.md`.

## Response states

The API returns a discriminated `state`: `answered`, `evidence_only`, `needs_clarification`, `unsupported_query`, `no_matches`, `insufficient_confidence`, `partial`, or `failed`. FDA source failures are distinct from successful no-match results. Partial answers identify the unavailable source. The backend accepts only known passage markers from the model and constructs the response from the original FDA excerpts.

## License, attribution & disclaimers

### Open-source license

SafeCite source code is offered under the MIT License. See [LICENSE](./LICENSE).

### openFDA data attribution and limitations

Drug enforcement recall and structured product labeling data are provided by the U.S. Food and Drug Administration through [openFDA](https://open.fda.gov). The FDA requests attribution when its openFDA materials are reused. SafeCite is an independent project; it is not affiliated with, endorsed by, or operated by the FDA. Do not interpret FDA/openFDA names or data as an endorsement of SafeCite.

openFDA is a public-data lookup service, not a complete or real-time regulatory feed. FDA notes that not all openFDA data has been validated for clinical or production use. Results may be incomplete or may not reflect the latest regulatory updates. SafeCite caps each search at five recalls and three labels; no matching result in this search does not confirm that a medication is safe or recall-free. Check the current [openFDA Terms of Service and attribution guidance](https://open.fda.gov/terms/) and [data licensing notes](https://open.fda.gov/license/) for source-specific terms. Some materials may be subject to third-party rights or exceptions.

### Medical and regulatory disclaimer

SafeCite is an informational citation and research tool only. It does not provide medical advice or clinical diagnosis and is not a substitute for professional healthcare judgment. Consult a licensed physician or pharmacist before starting, stopping, or changing any medication. Do not rely on openFDA or SafeCite to make medical-care decisions.

FDA's software oversight depends on a product's intended use and functionality. FDA's [January 2026 Clinical Decision Support Software guidance](https://www.fda.gov/regulatory-information/search-fda-guidance-documents/clinical-decision-support-software) explains that some patient- or caregiver-facing decision-support functions may meet the device definition. A disclaimer by itself does not determine SafeCite's regulatory status. This README is not a legal or regulatory determination; obtain qualified advice before clinical or commercial deployment.

### Privacy, contact, and no-PHI notice

SafeCite sends the user's question to Fireworks AI at `api.fireworks.ai` for medication extraction and evidence selection. With the optional Fireworks reranker, it also sends the question and FDA passages for scoring. It sends the extracted medication term to openFDA at `api.fda.gov` to search public FDA records. Do not enter names, prescription numbers, or other personal health information (PHI). SafeCite has no database and does not store query history; request data is used transiently to perform the lookup. Fireworks and FDA are separate services with their own terms and policies. Review the [Fireworks Privacy Notice](https://fireworks.ai/privacy-policy) and the [openFDA Terms](https://open.fda.gov/terms/).

Optional photo lookup requires explicit consent. The browser resizes the image and sends it to Fireworks AI for printed-text extraction only; SafeCite does not store the image. Users must confirm the extracted medication name before an openFDA search. Photo lookup does not identify pills by appearance.

Set `CONTACT_EMAIL` before building the frontend for a public deployment. SafeCite’s contact page, Privacy, Terms, and Accessibility pages use this address for privacy, legal, and accessibility requests. For Nexus Auto, confirm the account's model-routing and provider terms are acceptable. If the account can call a Fireworks-hosted open vision model directly, set `FIREWORKS_VISION_MODEL` to that model; otherwise the default `auto` uses the Nexus router and may route to a model available to the account. The UI and Privacy page disclose this routing.

## Project layout

```text
backend/app/       FastAPI API, core lookup policies, FDA and Fireworks clients
backend/tests/     Backend contract and domain tests
frontend/src/      Typed API client, lookup UI, citation navigation and styles
frontend/src/tests Frontend contract tests
frontend/public/   Legal/accessibility pages and static assets
.github/workflows/ CI, dependency, container, and security checks
PUBLIC_DEPLOYMENT.md Public deployment runbook and checklist
ARCHITECTURE.md    Application and safety contract
OPENFDA_SPEC.md    Upstream API reference
```

## Local verification

```sh
(cd backend && ../.venv/bin/python -m pytest)
(cd frontend && npm test && npm run build)
```
