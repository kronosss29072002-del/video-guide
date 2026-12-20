# Support Knowledge Pipeline

Daily-syncing scraper that pulls OptiSigns Help Center articles, converts them to clean Markdown, and uploads them (delta-only) to a **Google Gemini File Search** store. The store powers `OptiBot`, a support assistant queried via the Gemini Interactions API.

## Architecture

```
Zendesk Help Center  →  fetch_articles()  →  MarkdownConverter  →  ArticleWriter
                                                                     │
                                                                     ▼
                                                          data/markdown/*.md
                                                                     │
                                                                     ▼
                                                         sync_items() (sha256 delta)
                                                                     │
                                                                     ▼
                                            Gemini FileSearchStore (resumable upload)
                                                                     │
                                                                     ▼
                                                  Interactions API  →  OptiBot answer
```

- **Scraper**: cursor-paginated Zendesk client + curated must-have articles (YouTube how-tos required by the sanity check).
- **Converter**: HTML → Markdown (BeautifulSoup + markdownify), strips nav/footers/votes.
- **Vector store**: raw `httpx` against Gemini REST (the `google-genai` SDK had SSL/read timeouts in this environment).
- **Delta sync**: every document carries `customMetadata: {article_id, sha256, updated_at}`. A run re-renders each article, hashes it, and only uploads when the hash differs.

## Chunking strategy

Gemini chunks server-side with a whitespace algorithm. We pin it explicitly at upload time:

| Parameter | Value |
|---|---|
| `maxTokensPerChunk` | 400 |
| `maxOverlapTokens` | 50 |
| Strategy | whitespace (word-split) sliding window |

The public API does **not** expose the actual chunk count per document, so the pipeline logs a deterministic local estimate using the same sliding-window parameters over whitespace tokens. Last run: `total corpus chunks ≈ 166` across 32 files.

## Setup

```bash
cp .env.sample .env        # add your GEMINI_API_KEY from https://aistudio.google.com/apikey
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q   # 128 tests
```

## Run locally

```bash
# One-shot daily job (re-scrape → convert → delta upload → wait ACTIVE)
.venv/bin/python main.py

# Or just the retrieval sanity check
.venv/bin/python -m scripts.test_gemini_retrieval
.venv/bin/python -m scripts.test_gemini_retrieval "How do I add a YouTube video?"
```

## Docker

```bash
docker build --network=host -t support-kb-sync:local .
docker run --rm --network=host -e API_KEY="$GEMINI_API_KEY" \
    -v "$PWD/logs:/app/logs" support-kb-sync:local
```

`docker run -e API_KEY=... main.py` runs once and exits 0.

## Web UI (optional extra)

Minimal chat UI (stdlib server, no extra deps): `WEB_AUTH_DISABLED=1 .venv/bin/python web/server.py` → http://localhost:8000 (local dev). Endpoints: `GET /`, `GET /api/health`, `POST /api/ask` (reuses the Gemini retrieval path + attaches clickable Article URLs). `/api/ask` requires `Content-Type: application/json`, is rate-limited per IP before auth (10 req/min), caps concurrency at 4, returns generic upstream errors, and requires `Authorization: Bearer <WEB_AUTH_TOKEN>` unless `WEB_AUTH_DISABLED=1` (local only). Behind a reverse proxy set `WEB_TRUSTED_PROXIES` so rate limiting keys on the real client IP. The UI prompts for the token on 401. Deploy as a second Railway service (Settings → Build: Builder `Dockerfile`, Dockerfile Path `web/Dockerfile`; Healthcheck Path `/api/health`; env `GEMINI_API_KEY` + `WEB_AUTH_TOKEN`). Screenshot of the live UI: [`docs/web-screenshot.png`](docs/web-screenshot.png).

## Deploy (Railway, daily cron)

Production cron service (Settings → Build: Builder `Dockerfile`, Dockerfile Path `Dockerfile`; cron schedule `0 0 * * *` UTC (07:00 Vietnam); env `GEMINI_API_KEY` or `API_KEY`; no port/healthcheck). Run logs: Railway dashboard → service → Deployments → View Logs. Latest committed artefact: [`logs/last_run.json`](logs/last_run.json).

## Daily job logs

Each run writes:

- `logs/last_run.json` — structured artefact (counts, chunking config, remote states, per-file details)
- `logs/last_run.log` — human-readable tail
- `logs/run-<timestamp>.log` — immutable per-run log
- `state/gemini_store.json` — crash-safe resume state

Last run summary:

```
COUNTS: added=0 updated=0 skipped=32
EMBEDDED: files=0 chunks~=0 (total corpus chunks~=166)
REMOTE: documents=32 states={'STATE_ACTIVE': 32}
```

## Screenshot

The assistant correctly answers the assignment's sanity question with cited URLs:

![OptiBot answering "How do I add a YouTube video?"](docs/screenshot.png)

Source HTML: [`docs/screenshot.html`](docs/screenshot.html) (regenerate with `scripts/make_screenshot.py`).

## Project layout

`app/geministore/` (Gemini store, uploader, sync, retrieval), `app/processors/` (Markdown), `app/scraper/` (Zendesk + curated IDs), `scripts/`, `main.py` (daily job), `tests/` (128 tests, no network).
