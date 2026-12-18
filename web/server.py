"""Minimal OptiBot chat UI server (stdlib only, no extra dependencies).

Reuses the Milestone 4 Gemini retrieval path and exposes:
  GET  /            -> web/index.html chat UI
  GET  /api/health  -> {"ok", "store", "model"}
  POST /api/ask     -> {"answer", "citations", "article_urls"}

Run locally:
  .venv/bin/python web/server.py          # PORT defaults to 8000
"""

from __future__ import annotations

import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.geministore.config import (  # noqa: E402
    API_BASE,
    STORE_DISPLAY_NAME,
    get_client,
    get_model,
)
from app.geministore.retrieval import (  # noqa: E402
    answer_text,
    ask,
    extract_citations,
)
from app.geministore.store import load_state  # noqa: E402

WEB_DIR = Path(__file__).resolve().parent
INDEX_FILE = WEB_DIR / "index.html"
MD_DIR = PROJECT_ROOT / "data" / "markdown"

MAX_QUESTION_CHARS = 1000
MAX_BODY_BYTES = 16 * 1024
SNIPPET_CHARS = 240
ARTICLE_URL_RE = re.compile(r"Article URL:\s*(https?://[^\s)\]]+)", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")


def clean_snippet(source: str, limit: int = SNIPPET_CHARS) -> str:
    """Strip HTML tags/markdown artifacts and collapse whitespace."""
    text = TAG_RE.sub(" ", source or "")
    text = text.replace("---", " ")
    text = SPACE_RE.sub(" ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text

_ARTICLE_URLS: dict[str, str] | None = None


def article_url_map(md_dir: Path | None = None) -> dict[str, str]:
    """filename -> Article URL, read from local Markdown corpus (cached)."""
    global _ARTICLE_URLS
    if md_dir is None and _ARTICLE_URLS is not None:
        return _ARTICLE_URLS
    directory = Path(md_dir) if md_dir is not None else MD_DIR
    mapping: dict[str, str] = {}
    if directory.exists():
        for path in sorted(directory.glob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            match = ARTICLE_URL_RE.search(text)
            if match:
                mapping[path.name] = match.group(1).rstrip(").,];")
    if md_dir is None:
        _ARTICLE_URLS = mapping
    return mapping


def resolve_store_name(client=None) -> str:
    """Store name from state, else discovered by display name remotely."""
    state = load_state()
    name = (state.get("store_name") or "").strip()
    if name:
        return name
    client = get_client(client)
    response = client.get(f"{API_BASE}/fileSearchStores")
    response.raise_for_status()
    for store in response.json().get("fileSearchStores", []):
        if store.get("displayName") == STORE_DISPLAY_NAME:
            return store["name"]
    raise RuntimeError(
        "No Gemini File Search store found. Run main.py or "
        "scripts.setup_gemini_kb first."
    )


def enrich_citations(
    citations: list[dict], url_map: dict[str, str] | None = None
) -> list[dict]:
    """Dedupe citations per source file and attach clickable Article URLs."""
    url_map = article_url_map() if url_map is None else url_map
    seen: set[str] = set()
    result: list[dict] = []
    for citation in citations:
        file_name = citation.get("file_name") or ""
        key = file_name or (citation.get("document_uri") or "")
        if key in seen:
            continue
        seen.add(key)
        source = citation.get("source") or ""
        url = url_map.get(file_name)
        if not url:
            match = ARTICLE_URL_RE.search(source)
            if match:
                url = match.group(1).rstrip(").,];")
        result.append(
            {
                "file_name": file_name,
                "url": url,
                "snippet": clean_snippet(source),
            }
        )
    return result


def handle_ask(question: str, store_name: str | None = None) -> dict:
    """Run one question through Gemini retrieval; return API response dict."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be a non-empty string")
    question = question.strip()
    if len(question) > MAX_QUESTION_CHARS:
        raise ValueError(
            f"question too long (max {MAX_QUESTION_CHARS} characters)"
        )
    store = store_name or resolve_store_name()
    response = ask(question, store)
    citations = enrich_citations(extract_citations(response))
    return {
        "question": question,
        "answer": answer_text(response),
        "citations": citations,
        "article_urls": [c["url"] for c in citations if c.get("url")],
    }


class OptiBotHandler(BaseHTTPRequestHandler):
    server_version = "OptiBotWeb/1.0"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            if not INDEX_FILE.exists():
                self._send_json(404, {"error": "index.html not found"})
                return
            self._send(
                200,
                INDEX_FILE.read_bytes(),
                "text/html; charset=utf-8",
            )
            return
        if path == "/api/health":
            try:
                store = resolve_store_name()
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
            self._send_json(
                200,
                {"ok": True, "store": store, "model": get_model()},
            )
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path != "/api/ask":
            self._send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("invalid request body")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("request body must be a JSON object")
            result = handle_ask(payload.get("question"))
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001 — surface as JSON error
            self._send_json(502, {"error": f"{type(exc).__name__}: {exc}"})
            return
        self._send_json(200, result)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[web] {self.address_string()} - {fmt % args}")


def main() -> int:
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), OptiBotHandler)
    print(f"OptiBot web UI listening on http://0.0.0.0:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
