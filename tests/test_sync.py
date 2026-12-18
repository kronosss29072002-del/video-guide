"""Unit tests for delta sync (no network)."""

import hashlib

import httpx
import pytest

from app.geministore.sync import (
    items_from_articles,
    items_from_markdown_dir,
    remote_index,
    sha256_text,
    sync_items,
)
from app.processors.article_writer import ArticleWriter

API = "https://generativelanguage.googleapis.com/v1beta"
UPLOAD = "https://generativelanguage.googleapis.com/upload/v1beta"
STORE = "fileSearchStores/test-store"


def make_article(**overrides):
    article = {
        "id": 1,
        "title": "How to Add a YouTube Video",
        "body": "<p>Step content</p>",
        "html_url": "https://support.optisigns.com/hc/en-us/articles/1",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    article.update(overrides)
    return article


def test_items_from_articles_metadata_and_hash(tmp_path):
    writer = ArticleWriter(tmp_path)
    items = items_from_articles([make_article()], writer)
    assert len(items) == 1
    item = items[0]
    assert item["article_id"] == "1"
    assert item["filename"] == "how-to-add-a-youtube-video-1.md"
    assert item["sha256"] == sha256_text(item["content"])
    assert item["metadata"] == {
        "article_id": "1",
        "sha256": item["sha256"],
        "updated_at": "2026-01-01T00:00:00Z",
    }
    assert (tmp_path / item["filename"]).read_text(encoding="utf-8") == item["content"]


def test_items_from_articles_dedupes_ids(tmp_path):
    writer = ArticleWriter(tmp_path)
    items = items_from_articles(
        [make_article(id=1), make_article(id=1, title="Other")], writer
    )
    assert len(items) == 1


def test_items_from_markdown_dir_roundtrip(tmp_path):
    writer = ArticleWriter(tmp_path)
    items_from_articles([make_article()], writer)
    roundtrip = items_from_markdown_dir(tmp_path)
    assert len(roundtrip) == 1
    assert roundtrip[0]["article_id"] == "1"
    assert roundtrip[0]["sha256"] == sha256_text(
        (tmp_path / roundtrip[0]["filename"]).read_text(encoding="utf-8")
    )


def test_items_from_markdown_dir_missing_frontmatter_raises(tmp_path):
    (tmp_path / "bad.md").write_text("# no frontmatter", encoding="utf-8")
    with pytest.raises(ValueError, match="article_id"):
        items_from_markdown_dir(tmp_path)


def _fake_remote(docs):
    def handler(request):
        url = str(request.url)
        if request.method == "GET" and url.endswith("/documents"):
            return httpx.Response(200, json={"documents": docs})
        if request.method == "POST" and url.startswith(UPLOAD):
            body = request.content.decode("utf-8")
            return httpx.Response(
                200,
                headers={"x-goog-upload-url": "https://upload.example/s"},
                json={"name": "op", "chunking": "text/markdown" in body},
            )
        if request.method == "POST" and url == "https://upload.example/s":
            return httpx.Response(
                200,
                json={
                    "name": "op1",
                    "done": True,
                    "response": {"documentName": f"{STORE}/documents/new"},
                },
            )
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


def test_sync_adds_updates_skips(tmp_path):
    writer_articles = [
        make_article(id=1, title="Same"),
        make_article(id=2, title="Changed"),
        make_article(id=3, title="New"),
    ]
    items = items_from_articles(writer_articles, ArticleWriter(tmp_path), write_files=False)
    existing_docs = [
        {
            "name": f"{STORE}/documents/1",
            "displayName": items[0]["filename"],
            "customMetadata": [
                {"key": "article_id", "stringValue": "1"},
                {"key": "sha256", "stringValue": items[0]["sha256"]},
            ],
        },
        {
            "name": f"{STORE}/documents/2",
            "displayName": items[1]["filename"],
            "customMetadata": [
                {"key": "article_id", "stringValue": "2"},
                {"key": "sha256", "stringValue": "stale-hash"},
            ],
        },
    ]
    client = httpx.Client(transport=_fake_remote(existing_docs))
    result = sync_items(STORE, items, client=client, progress=None)
    assert result["counts"] == {"added": 1, "updated": 1, "skipped": 1}
    assert result["embedded_files"] == 2
    assert result["embedded_chunks"] > 0
    actions = {d["article_id"]: d["action"] for d in result["details"]}
    assert actions == {"1": "skipped", "2": "updated", "3": "added"}


def test_sync_all_skipped_when_hashes_match(tmp_path):
    items = items_from_articles(
        [make_article(id=1)], ArticleWriter(tmp_path), write_files=False
    )
    docs = [
        {
            "name": f"{STORE}/documents/1",
            "displayName": items[0]["filename"],
            "customMetadata": [
                {"key": "article_id", "stringValue": "1"},
                {"key": "sha256", "stringValue": items[0]["sha256"]},
            ],
        }
    ]
    result = sync_items(STORE, items, client=httpx.Client(transport=_fake_remote(docs)), progress=None)
    assert result["counts"] == {"added": 0, "updated": 0, "skipped": 1}
    assert result["embedded_files"] == 0


def test_sha256_text_deterministic():
    assert sha256_text("hello") == hashlib.sha256(b"hello").hexdigest()


def test_remote_index_by_id_and_name():
    docs = [
        {
            "name": f"{STORE}/documents/1",
            "displayName": "a.md",
            "customMetadata": [{"key": "article_id", "stringValue": "1"}],
        }
    ]
    by_id, by_name = remote_index(STORE, httpx.Client(transport=_fake_remote(docs)))
    assert "1" in by_id
    assert "a.md" in by_name
