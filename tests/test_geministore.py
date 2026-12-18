"""Unit tests for the Milestone 4 geministore package (no network).

Uses httpx.MockTransport to exercise the exact REST shapes that were
probed live against the Generative Language API.
"""

import json
from pathlib import Path

import httpx
import pytest

from app.geministore.chunking import (
    CHUNKING_CONFIG,
    MAX_OVERLAP_TOKENS,
    MAX_TOKENS_PER_CHUNK,
    chunk_stats,
    estimate_chunks,
)
from app.geministore.config import get_api_key, get_model, load_env
from app.geministore.retrieval import (
    answer_text,
    ask,
    build_interaction_payload,
    extract_citations,
)
from app.geministore.store import create_or_load_store, load_state, save_state
from app.geministore.uploader import (
    delete_document,
    list_documents,
    upload_bytes,
    upload_markdown_files,
    wait_until_ready,
)
from app.prompts import ASSISTANT_INSTRUCTIONS

API = "https://generativelanguage.googleapis.com/v1beta"
UPLOAD = "https://generativelanguage.googleapis.com/upload/v1beta"
STORE = "fileSearchStores/unit-test-store"


# ---------------------------------------------------------------- config


def test_get_api_key_missing_raises(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("app.geministore.config.ENV_FILE", Path("/nonexistent"))
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        get_api_key()


def test_env_file_overrides_shell_key(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text('GEMINI_API_KEY="AIza-from-file"\n', encoding="utf-8")
    monkeypatch.setattr("app.geministore.config.ENV_FILE", env)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-from-shell")
    assert get_api_key() == "AIza-from-file"


def test_load_env_parses_export_and_comments(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# comment\nexport GEMINI_MODEL='models/gemini-x'\nEMPTY=\nBADLINE\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("app.geministore.config.ENV_FILE", env)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    load_env()
    import os

    assert os.environ["GEMINI_MODEL"] == "models/gemini-x"


def test_get_model_default(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setattr("app.geministore.config.ENV_FILE", Path("/nonexistent"))
    assert get_model() == "models/gemini-3.5-flash-lite"


def test_api_key_env_fallback(monkeypatch, tmp_path):
    """Docker example uses -e API_KEY=... — accept it as a fallback."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("app.geministore.config.ENV_FILE", Path("/nonexistent"))
    monkeypatch.setenv("API_KEY", "AIza-docker-key")
    assert get_api_key() == "AIza-docker-key"


def test_get_api_key_placeholder_raises(monkeypatch, tmp_path):
    monkeypatch.delenv("API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=AIza...\n", encoding="utf-8")
    monkeypatch.setattr("app.geministore.config.ENV_FILE", env)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="placeholder"):
        get_api_key()


# --------------------------------------------------------------- prompts


def test_instructions_are_verbatim_from_assignment():
    """The exact system prompt text from the take-home PDF."""
    assert ASSISTANT_INSTRUCTIONS.startswith(
        "You are OptiBot, the customer-support bot for OptiSigns.com."
    )
    for bullet in (
        "Tone: helpful, factual, concise.",
        "Only answer using the uploaded docs.",
        "Max 5 bullet points; else link to the doc.",
        'Cite up to 3 "Article URL:" lines per reply.',
    ):
        assert bullet in ASSISTANT_INSTRUCTIONS


# -------------------------------------------------------------- chunking


def test_estimate_chunks_single_chunk():
    assert estimate_chunks("") == 0
    assert estimate_chunks("   ") == 0
    assert estimate_chunks("one two three") == 1


def test_estimate_chunks_exact_window():
    text = " ".join(f"w{i}" for i in range(MAX_TOKENS_PER_CHUNK))
    assert estimate_chunks(text) == 1


def test_estimate_chunks_sliding_window():
    # 800 tokens, window 400, overlap 50 -> stride 350:
    # starts 0 (covers 0-399), 350 (350-749), 700 (700-799) => 3
    text = " ".join(f"w{i}" for i in range(800))
    assert estimate_chunks(text) == 3


def test_estimate_chunks_invalid_params():
    with pytest.raises(ValueError):
        estimate_chunks("a b", max_tokens=0)
    with pytest.raises(ValueError):
        estimate_chunks("a b", max_tokens=10, overlap=10)
    with pytest.raises(ValueError):
        estimate_chunks("a b", max_tokens=10, overlap=-1)


def test_chunk_stats_batch():
    stats = chunk_stats(["one two", " ".join(["x"] * 800), ""])
    assert stats["files"] == 3
    assert stats["estimated_chunks"] == 1 + 3 + 0
    assert stats["max_tokens_per_chunk"] == MAX_TOKENS_PER_CHUNK
    assert stats["max_overlap_tokens"] == MAX_OVERLAP_TOKENS


def test_chunking_config_shape():
    assert CHUNKING_CONFIG == {
        "whiteSpaceConfig": {
            "maxTokensPerChunk": MAX_TOKENS_PER_CHUNK,
            "maxOverlapTokens": MAX_OVERLAP_TOKENS,
        }
    }


# ---------------------------------------------------------------- store


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_create_store_posts_correct_payload(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.geministore.store.STATE_FILE", tmp_path / "gemini_store.json"
    )
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"fileSearchStores": []})
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"name": STORE})

    client = _client(handler)
    name, state = create_or_load_store(client=client)
    assert name == STORE
    assert seen["method"] == "POST"
    assert seen["url"] == f"{API}/fileSearchStores"
    assert seen["body"]["embeddingModel"] == "models/gemini-embedding-2"
    assert state["store_name"] == STORE
    # persisted for the next run
    assert load_state()["store_name"] == STORE


def test_reuses_store_when_state_matches_remote(tmp_path, monkeypatch):
    state_file = tmp_path / "gemini_store.json"
    state_file.write_text(
        json.dumps({"store_name": STORE, "uploaded_files": ["a.md"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr("app.geministore.store.STATE_FILE", state_file)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200, json={"fileSearchStores": [{"name": STORE}]}
        )

    name, state = create_or_load_store(client=_client(handler))
    assert name == STORE
    assert state["uploaded_files"] == ["a.md"]
    assert calls == [f"{API}/fileSearchStores"]  # GET only, no POST


def test_recreates_when_store_gone_stale_state_resets(tmp_path, monkeypatch):
    state_file = tmp_path / "gemini_store.json"
    state_file.write_text(
        json.dumps({"store_name": "fileSearchStores/gone",
                    "uploaded_files": ["a.md"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr("app.geministore.store.STATE_FILE", state_file)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"fileSearchStores": []})
        return httpx.Response(200, json={"name": "fileSearchStores/fresh"})

    name, state = create_or_load_store(client=_client(handler))
    assert name == "fileSearchStores/fresh"
    # stale uploaded_files must not survive — new store is empty
    assert "uploaded_files" not in state or not state.get("uploaded_files")
    assert load_state()["store_name"] == "fileSearchStores/fresh"


def test_non_dict_state_treated_as_empty(tmp_path, monkeypatch):
    state_file = tmp_path / "gemini_store.json"
    state_file.write_text('"oops"', encoding="utf-8")
    monkeypatch.setattr("app.geministore.store.STATE_FILE", state_file)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"fileSearchStores": []})
        return httpx.Response(200, json={"name": STORE})

    name, state = create_or_load_store(client=_client(handler))
    assert name == STORE
    assert isinstance(state, dict)


def test_save_and_load_state_roundtrip(tmp_path, monkeypatch):
    state_file = tmp_path / "gemini_store.json"
    monkeypatch.setattr("app.geministore.store.STATE_FILE", state_file)
    save_state({"store_name": STORE, "file_count": 30})
    assert load_state() == {"store_name": STORE, "file_count": 30}


# -------------------------------------------------------------- uploader


def _upload_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if request.method == "POST" and url.startswith(UPLOAD):
        # resumable init — must carry the 5 protocol headers
        for header in (
            "X-Goog-Upload-Protocol",
            "X-Goog-Upload-Command",
            "X-Goog-Upload-Header-Content-Length",
            "X-Goog-Upload-Header-Content-Type",
            "X-Goog-Upload-File-Name",
        ):
            assert request.headers.get(header), f"missing {header}"
        assert request.headers["X-Goog-Upload-Command"] == "start"
        return httpx.Response(
            200,
            headers={
                "x-goog-upload-url": "https://upload.example/session/1"
            },
            json={"name": "op-init"},
        )
    if request.method == "POST" and url == "https://upload.example/session/1":
        assert request.headers["X-Goog-Upload-Command"] == "upload, finalize"
        assert request.headers["X-Goog-Upload-Offset"] == "0"
        assert len(request.content) > 0
        return httpx.Response(
            200,
            headers={"x-goog-upload-status": "final"},
            json={
                "name": f"{STORE}/upload/operations/op1",
                "done": True,
                "response": {"documentName": f"{STORE}/documents/doc1"},
            },
        )
    if request.method == "GET" and "/upload/operations/" in url:
        return httpx.Response(
            200,
            json={
                "name": url.rsplit("/", 1)[-1],
                "done": True,
                "response": {"documentName": f"{STORE}/documents/doc1"},
            },
        )
    if request.method == "GET" and url.endswith("/documents"):
        return httpx.Response(
            200,
            json={
                "documents": [
                    {
                        "name": f"{STORE}/documents/doc1",
                        "displayName": "a.md",
                        "state": "STATE_ACTIVE",
                    }
                ]
            },
        )
    return httpx.Response(404, json={"error": {"message": url}})


def test_upload_markdown_files_happy_path(tmp_path):
    md_dir = tmp_path / "md"
    md_dir.mkdir()
    (md_dir / "a.md").write_text("# A\n", encoding="utf-8")
    (md_dir / "b.md").write_text("# B\n", encoding="utf-8")

    marked = []
    uploaded = upload_markdown_files(
        STORE,
        md_dir,
        client=_client(_upload_handler),
        on_file_uploaded=lambda f, d: marked.append((f, d)),
        progress=None,
    )
    assert [f for f, _ in uploaded] == ["a.md", "b.md"]
    assert marked == uploaded
    assert all(d.startswith(f"{STORE}/documents/") for _, d in uploaded)


def test_upload_skips_already_tracked(tmp_path):
    md_dir = tmp_path / "md"
    md_dir.mkdir()
    (md_dir / "a.md").write_text("# A\n", encoding="utf-8")
    (md_dir / "b.md").write_text("# B\n", encoding="utf-8")

    uploaded = upload_markdown_files(
        STORE,
        md_dir,
        client=_client(_upload_handler),
        skip_filenames={"a.md"},
        progress=None,
    )
    assert [f for f, _ in uploaded] == ["b.md"]


def test_upload_empty_dir_raises(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="no .md files"):
        upload_markdown_files(
            STORE, empty, client=_client(_upload_handler), progress=None
        )


def test_wait_until_ready_counts_states():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "documents": [
                    {"name": "d1", "state": "STATE_ACTIVE"},
                    {"name": "d2", "state": "STATE_ACTIVE"},
                ]
            },
        )

    docs, counts = wait_until_ready(
        STORE,
        client=_client(handler),
        expected_count=2,
        timeout=5,
        progress=None,
    )
    assert len(docs) == 2
    assert counts == {"STATE_ACTIVE": 2}


def test_list_documents_paginates_via_next_page_token():
    """API returns 10/page and rejects pageSize — must follow nextPageToken."""
    pages = {
        None: {
            "documents": [
                {"name": f"d{i}", "state": "STATE_ACTIVE"} for i in range(10)
            ],
            "nextPageToken": "tok1",
        },
        "tok1": {
            "documents": [
                {"name": f"d{i}", "state": "STATE_ACTIVE"} for i in range(10, 20)
            ],
            "nextPageToken": "tok2",
        },
        "tok2": {
            "documents": [
                {"name": f"d{i}", "state": "STATE_ACTIVE"} for i in range(20, 30)
            ],
            "nextPageToken": None,
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        token = request.url.params.get("pageToken")
        return httpx.Response(200, json=pages[token])

    docs = list_documents(STORE, client=_client(handler))
    assert len(docs) == 30
    assert docs[0]["name"] == "d0"
    assert docs[-1]["name"] == "d29"


def test_list_documents_parses():
    client = _client(_upload_handler)
    docs = list_documents(STORE, client=client)
    assert docs[0]["state"] == "STATE_ACTIVE"


# ------------------------------------------------------------- retrieval


def test_payload_shape_snake_case_tools():
    payload = build_interaction_payload(
        "How do I add a video?",
        STORE,
        model="models/gemini-3.5-flash-lite",
        system_instruction="Be terse.",
    )
    assert payload == {
        "model": "models/gemini-3.5-flash-lite",
        "input": "How do I add a video?",
        "system_instruction": "Be terse.",
        "tools": [
            {"type": "file_search", "file_search_store_names": [STORE]}
        ],
    }


def test_payload_defaults_model_and_instructions(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setattr(
        "app.geministore.config.ENV_FILE", Path("/nonexistent")
    )
    payload = build_interaction_payload("q", STORE)
    assert payload["model"] == "models/gemini-3.5-flash-lite"
    assert payload["system_instruction"] == ASSISTANT_INSTRUCTIONS


def test_ask_rejects_empty_inputs():
    with pytest.raises(ValueError, match="question"):
        ask("  ", STORE, client=_client(lambda r: httpx.Response(200)))
    with pytest.raises(ValueError, match="store_name"):
        ask("q", "  ", client=_client(lambda r: httpx.Response(200)))


def test_ask_retries_on_504_then_succeeds():
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(
                504,
                json={"error": {"code": "deadline_exceeded", "message": "x"}},
            )
        return httpx.Response(200, json={"id": "ok", "steps": []})

    response = ask(
        "q", STORE, client=_client(handler), max_attempts=3
    )
    assert response["id"] == "ok"
    assert attempts["n"] == 2


def test_ask_raises_on_non_retryable_400():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"code": "invalid_request", "message": "bad"}}
        )

    with pytest.raises(httpx.HTTPStatusError):
        ask("q", STORE, client=_client(handler), max_attempts=3)


def test_ask_exhausts_retries_on_persistent_504():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            504, json={"error": {"code": "deadline_exceeded", "message": "x"}}
        )

    with pytest.raises(httpx.HTTPStatusError):
        ask("q", STORE, client=_client(handler), max_attempts=2)


def test_extract_citations_real_shape():
    # annotation keys probed live: file_name, source, document_uri, ...
    response = {
        "steps": [
            {
                "type": "model_output",
                "content": [
                    {
                        "type": "text",
                        "text": "Use the YouTube app.",
                        "annotations": [
                            {
                                "type": "file_citation",
                                "file_name": "youtube.md",
                                "source": "# YouTube\nPaste the URL...",
                                "document_uri": STORE,
                                "start_index": 0,
                                "end_index": 20,
                            }
                        ],
                    }
                ],
            }
        ]
    }
    assert answer_text(response) == "Use the YouTube app."
    citations = extract_citations(response)
    assert citations == [
        {
            "file_name": "youtube.md",
            "source": "# YouTube\nPaste the URL...",
            "document_uri": STORE,
        }
    ]


def test_extract_citations_empty_and_non_model_steps():
    response = {
        "steps": [
            {"type": "tool", "content": []},
            {"type": "model_output", "content": [{"type": "text", "text": "x"}]},
        ]
    }
    assert extract_citations(response) == []
    assert answer_text(response) == "x"
