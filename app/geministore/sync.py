"""Delta sync: compare rendered Markdown against remote Gemini documents.

The remote FileSearchStore is the source of truth: every uploaded document
carries ``customMetadata`` with ``article_id`` and ``sha256``. A daily run
re-renders each article and:

  * skips  -> article_id exists remotely and sha256 matches
  * updates-> article_id exists remotely but sha256 differs
              (upload replacement first, then delete the old document)
  * adds   -> no remote document for that article_id
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import httpx

from app.geministore.chunking import estimate_chunks
from app.geministore.uploader import (
    delete_document,
    list_documents,
    upload_bytes,
)
from app.processors.article_writer import ArticleWriter

_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _metadata_from_doc(doc: dict) -> dict[str, str]:
    meta: dict[str, str] = {}
    for entry in doc.get("customMetadata") or []:
        key = entry.get("key")
        if key is None:
            continue
        if "stringValue" in entry:
            meta[str(key)] = str(entry["stringValue"])
        elif "numericValue" in entry:
            meta[str(key)] = str(entry["numericValue"])
    return meta


def items_from_articles(
    articles: list[dict],
    writer: ArticleWriter,
    write_files: bool = True,
) -> list[dict]:
    """Render raw Zendesk articles into sync items (+ write .md files)."""
    items: list[dict] = []
    seen_ids: set[str] = set()
    for article in articles:
        article_id = article.get("id")
        if article_id is None or str(article_id) in seen_ids:
            continue
        filename, content = writer.render(article)
        if write_files:
            writer.output_dir.mkdir(parents=True, exist_ok=True)
            (writer.output_dir / filename).write_text(content, encoding="utf-8")
        sha = sha256_text(content)
        metadata = {
            "article_id": str(article_id),
            "sha256": sha,
            "updated_at": str(article.get("updated_at") or ""),
        }
        items.append(
            {
                "article_id": str(article_id),
                "filename": filename,
                "content": content,
                "sha256": sha,
                "updated_at": metadata["updated_at"],
                "metadata": metadata,
            }
        )
        seen_ids.add(str(article_id))
    return items


def items_from_markdown_dir(md_dir) -> list[dict]:
    """Build sync items from existing Markdown files (frontmatter parsed)."""
    items: list[dict] = []
    for path in sorted(Path(md_dir).glob("*.md")):
        content = path.read_text(encoding="utf-8")
        match = _FRONTMATTER_RE.match(content)
        front = match.group(1) if match else ""
        article_id = None
        updated_at = ""
        for line in front.splitlines():
            if line.startswith("article_id:"):
                article_id = line.split(":", 1)[1].strip()
            elif line.startswith("updated_at:"):
                updated_at = line.split(":", 1)[1].strip()
        if not article_id:
            raise ValueError(f"{path.name}: missing article_id frontmatter")
        sha = sha256_text(content)
        items.append(
            {
                "article_id": article_id,
                "filename": path.name,
                "content": content,
                "sha256": sha,
                "updated_at": updated_at,
                "metadata": {
                    "article_id": article_id,
                    "sha256": sha,
                    "updated_at": updated_at,
                },
            }
        )
    return items


def remote_index(
    store_name: str, client: httpx.Client
) -> tuple[dict[str, dict], dict[str, dict]]:
    """Return (by_article_id, by_filename) indexes of remote documents."""
    docs = list_documents(store_name, client=client)
    by_id: dict[str, dict] = {}
    by_name: dict[str, dict] = {}
    for doc in docs:
        meta = _metadata_from_doc(doc)
        entry = {"doc": doc, "metadata": meta}
        article_id = meta.get("article_id")
        if article_id:
            by_id[article_id] = entry
        display_name = doc.get("displayName")
        if display_name:
            by_name[display_name] = entry
    return by_id, by_name


def sync_items(
    store_name: str,
    items: list[dict],
    client: httpx.Client | None = None,
    progress=print,
) -> dict:
    """Upload only the delta and return counts + details."""
    from app.geministore.config import get_client

    client = get_client(client)
    by_id, by_name = remote_index(store_name, client)

    counts = {"added": 0, "updated": 0, "skipped": 0}
    details: list[dict] = []
    chunks_embedded = 0

    for item in items:
        article_id = item["article_id"]
        filename = item["filename"]
        existing = by_id.get(article_id) or by_name.get(filename)
        remote_sha = existing["metadata"].get("sha256") if existing else None

        if existing is not None and remote_sha == item["sha256"]:
            counts["skipped"] += 1
            details.append(
                {"action": "skipped", "filename": filename, "article_id": article_id}
            )
            if progress:
                progress(f"  skipped {filename}")
            continue

        action = "added" if existing is None else "updated"
        document = upload_bytes(
            client,
            store_name,
            filename,
            item["content"].encode("utf-8"),
            metadata=item["metadata"],
        )
        # replacement uploaded successfully -> remove the old document
        if existing is not None:
            delete_document(existing["doc"]["name"], client=client)
        chunks = estimate_chunks(item["content"])
        chunks_embedded += chunks
        counts[action] += 1
        details.append(
            {
                "action": action,
                "filename": filename,
                "article_id": article_id,
                "document": document,
                "estimated_chunks": chunks,
            }
        )
        if progress:
            progress(
                f"  {action} {filename} -> {document} "
                f"(~{chunks} chunks)"
            )

    return {
        "counts": counts,
        "details": details,
        "files": len(items),
        "embedded_files": counts["added"] + counts["updated"],
        "embedded_chunks": chunks_embedded,
    }
