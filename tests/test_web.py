"""Tests for the minimal OptiBot web UI server (no network)."""

import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from app.geministore.store import save_state
from web import server as web_server


def _fake_interaction():
    return {
        "steps": [
            {
                "type": "model_output",
                "content": [
                    {
                        "type": "text",
                        "text": "Go to Files/Assets and select the YouTube app.",
                        "annotations": [
                            {
                                "type": "file_citation",
                                "file_name": "youtube.md",
                                "source": "Article URL: https://support.optisigns.com/hc/en-us/articles/1",
                                "document_uri": "fileSearchStores/s",
                            },
                            {
                                "type": "file_citation",
                                "file_name": "youtube.md",
                                "source": "duplicate chunk",
                                "document_uri": "fileSearchStores/s",
                            },
                            {
                                "type": "file_citation",
                                "file_name": "other.md",
                                "source": "no url in snippet",
                                "document_uri": "fileSearchStores/s",
                            },
                        ],
                    }
                ],
            }
        ]
    }


def test_article_url_map_reads_urls_from_markdown(tmp_path):
    (tmp_path / "a.md").write_text(
        "# A\n\nArticle URL: https://support.optisigns.com/hc/en-us/articles/1\n",
        encoding="utf-8",
    )
    mapping = web_server.article_url_map(tmp_path)
    assert mapping == {"a.md": "https://support.optisigns.com/hc/en-us/articles/1"}


def test_clean_snippet_strips_html_and_truncates():
    assert web_server.clean_snippet("A <a id=\"x\"></a>  B --- C") == "A B C"
    long = web_server.clean_snippet("x " * 500)
    assert long.endswith("…")
    assert len(long) <= web_server.SNIPPET_CHARS


def test_enrich_citations_dedupes_and_attaches_urls(tmp_path):
    (tmp_path / "youtube.md").write_text(
        "Article URL: https://support.optisigns.com/hc/en-us/articles/360051014713\n",
        encoding="utf-8",
    )
    from app.geministore.retrieval import extract_citations

    raw = extract_citations(_fake_interaction())
    enriched = web_server.enrich_citations(raw, web_server.article_url_map(tmp_path))
    assert len(enriched) == 2
    assert enriched[0]["file_name"] == "youtube.md"
    assert enriched[0]["url"] == "https://support.optisigns.com/hc/en-us/articles/360051014713"
    assert enriched[1]["file_name"] == "other.md"
    assert enriched[1]["url"] is None


def test_enrich_citations_falls_back_to_snippet_url():
    from app.geministore.retrieval import extract_citations

    raw = extract_citations(_fake_interaction())
    enriched = web_server.enrich_citations(raw, {})
    assert enriched[0]["url"] == "https://support.optisigns.com/hc/en-us/articles/1"


def test_handle_ask_validation():
    with pytest.raises(ValueError):
        web_server.handle_ask("   ")
    with pytest.raises(ValueError, match="too long"):
        web_server.handle_ask("x" * (web_server.MAX_QUESTION_CHARS + 1))


def test_handle_ask_builds_response(monkeypatch):
    monkeypatch.setattr(
        web_server, "ask", lambda question, store: _fake_interaction()
    )
    monkeypatch.setattr(
        web_server,
        "article_url_map",
        lambda md_dir=None: {"youtube.md": "https://support.optisigns.com/hc/en-us/articles/360051014713"},
    )
    result = web_server.handle_ask("How do I add a YouTube video?", store_name="fileSearchStores/s")
    assert result["answer"] == "Go to Files/Assets and select the YouTube app."
    assert result["article_urls"] == [
        "https://support.optisigns.com/hc/en-us/articles/360051014713"
    ]


def test_resolve_store_name_from_state(tmp_path, monkeypatch):
    state_file = tmp_path / "gemini_store.json"
    monkeypatch.setattr("app.geministore.store.STATE_FILE", state_file)
    save_state({"store_name": "fileSearchStores/from-state"})
    assert web_server.resolve_store_name() == "fileSearchStores/from-state"


def test_resolve_store_name_discovers_remote(tmp_path, monkeypatch):
    state_file = tmp_path / "gemini_store.json"
    monkeypatch.setattr("app.geministore.store.STATE_FILE", state_file)

    def handler(request):
        return httpx.Response(
            200,
            json={
                "fileSearchStores": [
                    {"name": "fileSearchStores/other", "displayName": "x"},
                    {
                        "name": "fileSearchStores/ours",
                        "displayName": web_server.STORE_DISPLAY_NAME,
                    },
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert web_server.resolve_store_name(client=client) == "fileSearchStores/ours"


def test_resolve_store_name_missing_raises(tmp_path, monkeypatch):
    state_file = tmp_path / "gemini_store.json"
    monkeypatch.setattr("app.geministore.store.STATE_FILE", state_file)
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"fileSearchStores": []})
        )
    )
    with pytest.raises(RuntimeError, match="No Gemini File Search store"):
        web_server.resolve_store_name(client=client)


@pytest.fixture()
def live_server(monkeypatch):
    web_server.reset_rate_limits()
    monkeypatch.delenv("WEB_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(
        web_server, "ask", lambda question, store: _fake_interaction()
    )
    monkeypatch.setattr(
        web_server,
        "article_url_map",
        lambda md_dir=None: {"youtube.md": "https://support.optisigns.com/hc/en-us/articles/360051014713"},
    )
    monkeypatch.setattr(
        web_server, "resolve_store_name", lambda client=None: "fileSearchStores/s"
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web_server.OptiBotHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield base
    httpd.shutdown()
    httpd.server_close()
    web_server.reset_rate_limits()


def test_http_get_index_and_health(live_server):
    index = httpx.get(live_server + "/")
    assert index.status_code == 200
    assert "OptiBot" in index.text
    assert "text/html" in index.headers["content-type"]

    health = httpx.get(live_server + "/api/health")
    assert health.status_code == 200
    data = health.json()
    assert data["ok"] is True
    assert "store" not in data

    assert httpx.get(live_server + "/nope").status_code == 404


def test_health_error_is_generic(live_server, monkeypatch):
    monkeypatch.setattr(
        web_server,
        "resolve_store_name",
        lambda client=None: (_ for _ in ()).throw(RuntimeError("secret store info")),
    )
    res = httpx.get(live_server + "/api/health")
    assert res.status_code == 500
    assert res.json() == {"ok": False}


def test_http_post_ask_ok(live_server):
    res = httpx.post(
        live_server + "/api/ask",
        json={"question": "How do I add a YouTube video?"},
    )
    assert res.status_code == 200
    data = res.json()
    assert "YouTube" in data["answer"]
    assert data["citations"][0]["url"].endswith("/360051014713")


def test_http_post_ask_bad_body(live_server):
    res = httpx.post(live_server + "/api/ask", json={"question": "  "})
    assert res.status_code == 400
    assert "error" in res.json()

    res = httpx.post(
        live_server + "/api/ask",
        content=b"not json",
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 400


def test_http_post_requires_json_content_type(live_server):
    res = httpx.post(
        live_server + "/api/ask",
        content=b'{"question":"hi"}',
        headers={"Content-Type": "text/plain"},
    )
    assert res.status_code == 415


def test_http_post_ask_upstream_error_hides_details(live_server, monkeypatch):
    def boom(question, store):
        raise RuntimeError("gemini down with secret url")

    monkeypatch.setattr(web_server, "ask", boom)
    res = httpx.post(live_server + "/api/ask", json={"question": "hi"})
    assert res.status_code == 502
    data = res.json()
    assert data["error"] == "upstream request failed"
    assert "secret" not in json.dumps(data)
    assert data["request_id"]


def test_http_post_rate_limited(live_server):
    for _ in range(web_server.RATE_LIMIT_MAX_REQUESTS):
        res = httpx.post(live_server + "/api/ask", json={"question": "hi"})
        assert res.status_code == 200
    res = httpx.post(live_server + "/api/ask", json={"question": "hi"})
    assert res.status_code == 429


def test_rate_limit_window_rolls_over():
    web_server.reset_rate_limits()
    try:
        for i in range(web_server.RATE_LIMIT_MAX_REQUESTS):
            assert web_server.rate_limit_allow("1.2.3.4", now=100.0 + i * 0.1)
        assert not web_server.rate_limit_allow("1.2.3.4", now=100.5)
        assert web_server.rate_limit_allow("1.2.3.4", now=100.0 + 61.0)
        assert web_server.rate_limit_allow(
            "5.6.7.8", now=100.5
        )  # different IP unaffected
    finally:
        web_server.reset_rate_limits()


def test_http_post_optional_bearer_auth(live_server, monkeypatch):
    monkeypatch.setenv("WEB_AUTH_TOKEN", "s3cret-token")
    res = httpx.post(live_server + "/api/ask", json={"question": "hi"})
    assert res.status_code == 401
    res = httpx.post(
        live_server + "/api/ask",
        json={"question": "hi"},
        headers={"Authorization": "Bearer wrong"},
    )
    assert res.status_code == 401
    res = httpx.post(
        live_server + "/api/ask",
        json={"question": "hi"},
        headers={"Authorization": "Bearer s3cret-token"},
    )
    assert res.status_code == 200
