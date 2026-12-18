"""Daily job: re-scrape help center -> convert to Markdown -> upload delta.

    docker run --rm -e API_KEY=... <image> main.py

Single-run entry point (exits 0 on success). Steps:
  1. Re-scrape the newest 30 articles + curated must-have articles (YouTube).
  2. Render Markdown in memory (and refresh data/markdown/*.md on disk).
  3. Compare sha256 metadata against remote documents -> added/updated/skipped.
  4. Upload only the delta, log counts, persist logs/last_run.json + log file.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.geministore.chunking import CHUNKING_CONFIG, estimate_chunks  # noqa: E402
from app.geministore.config import LOG_DIR, get_client, get_model  # noqa: E402
from app.geministore.store import (  # noqa: E402
    create_or_load_store,
    load_state,
    save_state,
)
from app.geministore.sync import items_from_articles, sync_items  # noqa: E402
from app.geministore.uploader import list_documents, wait_until_ready  # noqa: E402
from app.processors.article_writer import ArticleWriter  # noqa: E402
from app.scraper.curated import fetch_articles_with_curated  # noqa: E402
from app.scraper.zendesk_client import ZendeskClient  # noqa: E402

MD_DIR = PROJECT_ROOT / "data" / "markdown"
ARTICLES_FILE = PROJECT_ROOT / "data" / "articles" / "articles.json"
TARGET_ARTICLES = 30


class _Tee:
    """Write progress lines to stdout and to an in-memory buffer."""

    def __init__(self):
        self.lines: list[str] = []

    def __call__(self, message: str = "") -> None:
        print(message)
        self.lines.append(str(message))


def _write_logs(result: dict, lines: list[str]) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    last_run = LOG_DIR / "last_run.json"
    last_run.write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    stamp = result["finished_at"].replace(":", "-").replace("+", "_")
    run_log = LOG_DIR / f"run-{stamp}.log"
    run_log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    latest = LOG_DIR / "last_run.log"
    latest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return last_run


def main() -> int:
    started = datetime.now(timezone.utc)
    log = _Tee()
    log("========== DAILY KNOWLEDGE SYNC ==========")

    client = get_client()
    store_name, state = create_or_load_store(client=client)
    log(f"store: {store_name}")
    log(f"model: {get_model()}")
    log(
        "chunking: "
        f"maxTokensPerChunk={CHUNKING_CONFIG['whiteSpaceConfig']['maxTokensPerChunk']} "
        f"maxOverlapTokens={CHUNKING_CONFIG['whiteSpaceConfig']['maxOverlapTokens']}"
    )

    # 1. re-scrape
    log("[1/4] re-scraping help center...")
    with ZendeskClient() as zendesk:
        articles = fetch_articles_with_curated(
            zendesk, target=TARGET_ARTICLES
        )
    log(f"      fetched {len(articles)} articles")
    ARTICLES_FILE.parent.mkdir(parents=True, exist_ok=True)
    ARTICLES_FILE.write_text(
        json.dumps(articles, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 2. render Markdown (in memory + on disk)
    log("[2/4] converting HTML -> Markdown...")
    writer = ArticleWriter(MD_DIR)
    items = items_from_articles(articles, writer, write_files=True)
    log(f"      rendered {len(items)} markdown files")

    # 3. compare + 4. upload delta
    log("[3/4] comparing hashes against remote documents...")
    sync = sync_items(store_name, items, client=client, progress=log)

    log("[4/4] waiting for ingestion...")
    expected = len(items)
    documents, states = wait_until_ready(
        store_name,
        client=client,
        expected_count=expected,
        timeout=600,
        progress=log,
    )

    counts = sync["counts"]
    total_chunks = sum(estimate_chunks(item["content"]) for item in items)
    finished = datetime.now(timezone.utc)
    result = {
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "store_name": store_name,
        "model": get_model(),
        "articles_fetched": len(articles),
        "files": sync["files"],
        "counts": counts,
        "embedded_files": sync["embedded_files"],
        "embedded_chunks": sync["embedded_chunks"],
        "total_chunks_estimate": total_chunks,
        "chunking": {
            "strategy": "whitespace",
            "max_tokens_per_chunk": CHUNKING_CONFIG["whiteSpaceConfig"][
                "maxTokensPerChunk"
            ],
            "max_overlap_tokens": CHUNKING_CONFIG["whiteSpaceConfig"][
                "maxOverlapTokens"
            ],
        },
        "remote_documents": len(documents),
        "remote_states": states,
        "details": sync["details"],
    }
    log(
        "COUNTS: "
        f"added={counts['added']} updated={counts['updated']} "
        f"skipped={counts['skipped']}"
    )
    log(
        f"EMBEDDED: files={sync['embedded_files']} "
        f"chunks~={sync['embedded_chunks']} "
        f"(total corpus chunks~={total_chunks})"
    )
    log(f"REMOTE: documents={len(documents)} states={states}")

    state.update(
        {
            "model": get_model(),
            "file_count": len(documents),
            "completed": states.get("STATE_ACTIVE", 0),
            "last_run": finished.isoformat(),
            "last_counts": counts,
            "chunking": result["chunking"],
            "total_chunks_estimate": total_chunks,
            "uploaded_files": sorted(item["filename"] for item in items),
        }
    )
    save_state(state)
    last_run = _write_logs(result, log.lines)
    log(f"last run artefact: {last_run.relative_to(PROJECT_ROOT)}")

    active = states.get("STATE_ACTIVE", 0)
    if active != len(documents):
        log(f"SUMMARY: PARTIAL — {len(documents) - active} document(s) not ACTIVE")
        return 1
    log(f"SUMMARY: OK — {len(documents)}/{len(documents)} documents ACTIVE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
