"""Milestone 4 (Gemini path): create/reuse FileSearchStore, upload Markdown
files (with delta detection + chunking metadata), poll ingestion status.

Usage:
    .venv/bin/python -m scripts.setup_gemini_kb
"""

from pathlib import Path

from app.geministore.chunking import CHUNKING_CONFIG, estimate_chunks
from app.geministore.config import get_client, get_model
from app.geministore.store import create_or_load_store, save_state
from app.geministore.sync import items_from_markdown_dir, sync_items
from app.geministore.uploader import wait_until_ready

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MD_DIR = PROJECT_ROOT / "data" / "markdown"


def main() -> int:
    print("========== MILESTONE 4 (GEMINI): KNOWLEDGE BASE ==========")
    client = get_client()
    model = get_model()
    print(f"model: {model}")
    ws = CHUNKING_CONFIG["whiteSpaceConfig"]
    print(
        "chunking: whitespace "
        f"maxTokensPerChunk={ws['maxTokensPerChunk']} "
        f"maxOverlapTokens={ws['maxOverlapTokens']}"
    )

    # 4.2 — create (or reuse) the file search store
    print("[4.2] creating file search store...")
    store_name, state = create_or_load_store(client=client)
    print(f"      store: {store_name}")

    # 4.3 — upload only the delta (remote sha256 metadata is the source
    # of truth; fresh state still skips documents that are already there)
    print(f"[4.3] syncing *.md from {MD_DIR} ...")
    items = items_from_markdown_dir(MD_DIR)
    if not items:
        raise RuntimeError(f"no .md files found in {MD_DIR}")
    sync = sync_items(store_name, items, client=client)
    counts = sync["counts"]
    print(
        f"      added={counts['added']} updated={counts['updated']} "
        f"skipped={counts['skipped']}"
    )
    total_chunks = sum(estimate_chunks(item["content"]) for item in items)
    print(
        f"EMBEDDED: files={sync['embedded_files']} "
        f"chunks~={sync['embedded_chunks']} "
        f"(total corpus chunks~={total_chunks})"
    )

    # 4.4 — poll until every document is STATE_ACTIVE, report counts
    print("[4.4] waiting for ingestion...")
    documents, states = wait_until_ready(
        store_name,
        client=client,
        expected_count=len(items),
        timeout=600,
    )
    active = states.get("STATE_ACTIVE", 0)
    print(f"      done: total={len(documents)} states={states}")

    state.update(
        {
            "store_name": store_name,
            "model": model,
            "file_count": len(documents),
            "completed": active,
            "failed": len(documents) - active,
            "total_chunks_estimate": total_chunks,
            "chunking": {
                "strategy": "whitespace",
                "max_tokens_per_chunk": ws["maxTokensPerChunk"],
                "max_overlap_tokens": ws["maxOverlapTokens"],
            },
            "last_counts": counts,
            "uploaded_files": sorted(item["filename"] for item in items),
        }
    )
    save_state(state)

    if len(documents) - active:
        print(f"SUMMARY: PARTIAL — {len(documents) - active} file(s) not ACTIVE")
        return 1
    print(f"SUMMARY: OK — {active}/{len(documents)} files ready")
    print("state saved to state/gemini_store.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
