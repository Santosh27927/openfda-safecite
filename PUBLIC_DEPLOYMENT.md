# SafeCite Public Deployment Runbook

This runbook covers the operational steps that remain outside application code for a **public release**. Do not launch publicly until every **Operator action** item is complete.

The current **buildathon deployment** is intentionally narrower: local Docker, one backend process, in-memory rate limits, no Redis, Sentry disabled, a placeholder contact email, and no public domain/TLS/HSTS. The items below are the remaining public-release actions, not claims about the buildathon environment.

## What the repository now provides

- Nginx-served production frontend with strict CSP, security headers, gzip, asset caching, and `/api` proxying.
- Unprivileged frontend container and non-root backend container; runtime backend image excludes test tooling.
- In-memory per-IP and global rate limits for the single backend instance, plus Nginx edge rate limits and body-size limits. No Redis or multi-replica dependency is required.
- Production configuration validation: public HTTPS origin, allowed hosts, stable `SELECTION_TOKEN_SECRET` (32+ chars), and Fireworks credentials are required when `APP_ENV=production`.
- `Cache-Control: no-store`, request IDs, security headers, structured request logs, `/api/ready` (config-level), optional `?deep=true` Fireworks credential check, optional Sentry for public release (disabled by default), bounded provider retries, and circuit breakers.
- Bounded Docker log retention (`10m` per file, 3 files per container) and Uvicorn access-log duplication disabled. Nginx still logs minimal request metadata for security and reliability.
- Lazy raw FDA record loading: API responses omit full raw objects by default (`include_raw: true` opts in); the UI fetches raw records through the raw-record endpoint when the user opens “View raw FDA record.”
- Versioned `/api/v1/` routes with legacy aliases.
- Self-hosted fonts and production-ready Privacy, Terms, Accessibility, and Contact pages.
- Production Compose file with read-only containers, resource limits, health checks, and no backend port exposure.

## Operator actions before public launch

### 1. Secrets and configuration

1. Copy `.env.production.example` to `.env.production`.
2. Set a public HTTPS `FRONTEND_ORIGIN` and matching `ALLOWED_HOSTS`.
3. Generate a stable random `SELECTION_TOKEN_SECRET` of at least 32 characters.
4. Set `FIREWORKS_API_KEY` (or per-operation chat/rerank keys) from a secret manager.
   For Nexus Auto, confirm the account's model-routing and provider terms are acceptable. If the account can call a Fireworks-hosted open vision model directly, set `FIREWORKS_VISION_MODEL` to that model; otherwise the default `auto` uses the Nexus router and may route to a model available to the account.
5. Set `OPENFDA_API_KEY` if available.
6. Never commit `.env.production`; confirm `.gitignore`, `.dockerignore`, and git history contain no secrets.
7. Rotate any key previously used for local development.

### 2. Edge, DNS, and TLS

1. Point DNS at your CDN/load balancer.
2. Terminate TLS at the edge/reverse proxy and forward only to the frontend container.
3. Enable HTTP→HTTPS redirects and HSTS after HTTPS is verified. Set `HSTS_SECONDS=31536000` only when all subdomains are HTTPS-ready.
4. Enable WAF/managed bot protection, DDoS protection, request-body limits, and edge rate limits as a second layer.
5. Do **not** expose the backend container directly to the internet. Production Compose publishes only the frontend.
6. Set `SERVER_NAME` in `.env.production` to the public hostname.
7. If a CDN/ALB/Caddy sits in front of Nginx, mount a `safecite-realip.conf` file under `/etc/nginx/snippets/` with the provider's `real_ip_header` and `set_real_ip_from` directives; see `frontend/realip.conf.example`. Keep the backend on a private network.

### 3. Cost and abuse controls

1. Set hard monthly Fireworks budget alerts/quotas.
2. Review `RATE_LIMIT_LOOKUPS_PER_MINUTE`, `RATE_LIMIT_GLOBAL_PER_MINUTE`, `RATE_LIMIT_RAW_PER_MINUTE`, `RATE_LIMIT_IMAGE_PER_MINUTE`, and Nginx limits against expected traffic.
3. Monitor provider 429s, `evidence_only` fallbacks, circuit-open codes, and `RATE_LIMITED` responses.
4. Configure `FIREWORKS_VISION_MODEL` for photo lookup and monitor image extraction failures separately from chat and rerank.
5. Consider Cloudflare Turnstile or an API gateway if anonymous abuse appears.

### 4. Monitoring and incident response

1. For public release, create a Sentry project and set `SENTRY_DSN`; keep `SENTRY_TRACES_SAMPLE_RATE` low initially. Leave Sentry disabled for the buildathon deployment.
2. Scrape/alert on `/api/ready`, `/api/health`, 5xx rate, 429 rate, p95 latency, and provider failure codes. Use `/api/v1/ready?deep=true` in an external smoke monitor (not the 5-second container healthcheck) to validate Fireworks credentials without making every healthcheck call a paid provider request.
3. Configure log retention without query text or PHI. Application logs contain request ID, method, path, status, and duration only.
4. Add uptime checks from at least two regions.
5. Document rollback: redeploy the previous image digest and keep the shared `SELECTION_TOKEN_SECRET` unchanged during rolling deploys.

### 5. Privacy, legal, and accessibility review

1. Set `CONTACT_EMAIL` to a monitored address before building the frontend. The contact page and legal pages use this address.
2. Review and finalize `frontend/public/privacy.html`, `terms.html`, and `accessibility.html`.
3. Publish Privacy Policy, Terms, third-party data-sharing notice (Fireworks/OpenFDA), retention policy, and accessibility feedback process.
4. Obtain qualified legal/regulatory review for your intended audience and clinical-decision-support positioning. This repository is not legal advice.
5. Run an independent WCAG audit and test with keyboard/screen-reader users.

## Deploy

```sh
cp .env.production.example .env.production
# fill .env.production
docker compose --env-file .env.production -f docker-compose.prod.yml up --build -d
docker compose --env-file .env.production -f docker-compose.prod.yml ps
curl -fsS http://127.0.0.1:8080/api/ready
```

Put the HTTPS reverse proxy/CDN in front of the frontend port. Do not publish backend port 8000.

## Verification after deploy

```sh
curl -fsS https://safecite.example.com/api/health
curl -fsS https://safecite.example.com/api/ready
# optional provider credential smoke check:
curl -fsS "https://safecite.example.com/api/v1/ready?deep=true"
curl -fsSI https://safecite.example.com/ | grep -iE 'content-security|strict-transport|x-content-type|referrer-policy'
```

Verify:

- CSP has no console violations and fonts load from the same origin.
- `/api/v1/safecite/lookup` returns `Cache-Control: no-store` and `X-Request-ID`.
- A raw record opens through `/api/v1/safecite/raw/...` only when requested.
- Rate-limit bursts return 429 with `Retry-After` without reaching Fireworks.
- Optional photo lookup returns 429 for bursts, 413 for oversized images, 422 when consent, image validation, or no-printed-text checks fail (`IMAGE_NO_PRINTED_TEXT`), and 502/504 for Fireworks vision failures without storing the image.
- When Sentry is enabled for the public release, a test exception confirms stack-frame variables, source context, request bodies, query text, cookies, request headers, URL query parameters, gen-AI inputs/outputs, and database query data are disabled.
- Privacy/Terms/Accessibility links resolve in production.

## Rollback

1. Redeploy the last known-good image digest for backend and frontend.
2. Allow the single backend container to restart; in-memory rate-limit buckets reset automatically.
3. Confirm `/api/ready` and a direct medication-name lookup.
4. Investigate provider incidents through structured logs and Sentry when enabled for the public release.
