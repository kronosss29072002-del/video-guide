"""Minimal OptiBot chat UI server (stdlib only, no extra dependencies).

Reuses the Milestone 4 Gemini retrieval path and exposes:
  GET  /            -> web/index.html chat UI
  GET  /api/health  -> {"ok", "model"}
  POST /api/ask     -> {"answer", "citations", "article_urls"}

Run locally:
  .venv/bin/python web/server.py          # PORT defaults to 8000

Optional env:
  WEB_AUTH_TOKEN  require Authorization: Bearer <token> on /api/ask
"""

from __future__ import annotations

import hmac
import json
import os
import re
import sys
import threading
import time
import uuid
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
    load_env,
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
RATE_LIMIT_WINDOW_SECONDS = 60.0
RATE_LIMIT_MAX_REQUESTS = 10
MAX_CONCURRENT_ASKS = 4

ARTICLE_URL_RE = re.compile(r"Article URL:\s*(https?://[^\s)\]]+)", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")

# per-IP sliding window of request timestamps
_RATE_LOCK = threading.Lock()
_RATE_EVENTS: dict[str, list[float]] = {}
# bounded upstream concurrency (Gemini calls can be slow)
_ASK_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_ASKS)


_AUTH_TOKEN: str | None = None
_AUTH_RESOLVED = False


def resolve_auth_token() -> str | None:
    """Resolve the bearer token once (fail-closed).

    Returns the token string when auth is enabled, or ``None`` when
    ``WEB_AUTH_DISABLED=1`` is set (local development only). Raises
    ``RuntimeError`` if neither is configured — production must have a
    token. Calls :func:`load_env` so values from ``.env`` are honored.
    """
    global _AUTH_TOKEN, _AUTH_RESOLVED
    if _AUTH_RESOLVED:
        return _AUTH_TOKEN
    load_env()
    disabled = os.environ.get("WEB_AUTH_DISABLED", "").strip().lower()
    if disabled in ("1", "true", "yes"):
        _AUTH_TOKEN = None
    else:
        token = (os.environ.get("WEB_AUTH_TOKEN") or "").strip()
        if not token:
            raise RuntimeError(
                "WEB_AUTH_TOKEN is not set. Provide a bearer token for "
                "/api/ask, or set WEB_AUTH_DISABLED=1 for local dev."
            )
        _AUTH_TOKEN = token
    _AUTH_RESOLVED = True
    return _AUTH_TOKEN


def reset_auth_token() -> None:
    """Clear the cached token — used by tests."""
    global _AUTH_TOKEN, _AUTH_RESOLVED
    _AUTH_TOKEN = None
    _AUTH_RESOLVED = False


def _trusted_proxies() -> set[str]:
    """Comma-separated list of proxy IPs trusted to set X-Forwarded-For."""
    raw = os.environ.get("WEB_TRUSTED_PROXIES", "").strip()
    if not raw:
        return set()
    return {ip.strip() for ip in raw.split(",") if ip.strip()}


def rate_limit_allow(client_ip: str, now: float | None = None) -> bool:
    """Sliding-window per-IP rate limiter. Returns False when over limit."""
    now = time.monotonic() if now is None else now
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    with _RATE_LOCK:
        events = [t for t in _RATE_EVENTS.get(client_ip, []) if t > cutoff]
        if len(events) >= RATE_LIMIT_MAX_REQUESTS:
            _RATE_EVENTS[client_ip] = events
            return False
        events.append(now)
        _RATE_EVENTS[client_ip] = events
        # opportunistic prune to keep memory bounded — evict entries
        # whose most recent timestamp is older than the window cutoff,
        # not just empty lists (the old check leaked memory under load)
        if len(_RATE_EVENTS) > 1000:
            stale = [
                k
                for k, v in _RATE_EVENTS.items()
                if not v or v[-1] <= cutoff
            ]
            for k in stale:
                _RATE_EVENTS.pop(k, None)
    return True


def reset_rate_limits() -> None:
    with _RATE_LOCK:
        _RATE_EVENTS.clear()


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
                resolve_store_name()
            except Exception:  # noqa: BLE001 — log server-side only
                print(f"[web] health check failed: {type(sys.exc_info()[1]).__name__}")
                self._send_json(500, {"ok": False})
                return
            self._send_json(
                200,
                {"ok": True, "model": get_model()},
            )
            return
        self._send_json(404, {"error": "not found"})

    def _authorized(self) -> bool:
        token = resolve_auth_token()
        if token is None:  # WEB_AUTH_DISABLED=1
            return True
        header = self.headers.get("Authorization") or ""
        scheme, _, supplied = header.partition(" ")
        if scheme.lower() != "bearer":
            return False
        return hmac.compare_digest(supplied.strip(), token)

    def _resolve_client_ip(self) -> str:
        """Resolve the real client IP behind trusted reverse proxies.

        Walks ``X-Forwarded-For`` right-to-left and returns the first IP
        that is not in the trusted-proxy set. Falls back to the socket
        peer when the header is absent or all entries are trusted.
        """
        socket_ip = self.client_address[0] if self.client_address else "unknown"
        trusted = _trusted_proxies()
        if socket_ip not in trusted:
            return socket_ip
        forwarded = self.headers.get("X-Forwarded-For") or ""
        ips = [ip.strip() for ip in forwarded.split(",") if ip.strip()]
        for ip in reversed(ips):
            if ip and ip not in trusted:
                return ip
        return socket_ip

    def do_POST(self) -> None:  # noqa: N802
        request_id = uuid.uuid4().hex[:8]
        path = self.path.split("?", 1)[0]
        if path != "/api/ask":
            self._send_json(404, {"error": "not found"})
            return
        # Rate limit FIRST — before auth — so token brute-force is
        # throttled by the same per-IP window as legitimate requests.
        client_ip = self._resolve_client_ip()
        if not rate_limit_allow(client_ip):
            self._send_json(429, {"error": "rate limit exceeded, try again later"})
            return
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0]
        if content_type.strip().lower() != "application/json":
            self._send_json(
                415, {"error": "Content-Type must be application/json"}
            )
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("invalid request body")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("request body must be a JSON object")
            question = payload.get("question")
            if not isinstance(question, str) or not question.strip():
                raise ValueError("question must be a non-empty string")
            if len(question.strip()) > MAX_QUESTION_CHARS:
                raise ValueError(
                    f"question too long (max {MAX_QUESTION_CHARS} characters)"
                )
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": str(exc)})
            return
        # check outer timeout budget before taking a concurrency slot
        acquired = _ASK_SEMAPHORE.acquire(timeout=5.0)
        if not acquired:
            self._send_json(503, {"error": "server busy, try again later"})
            return
        try:
            result = handle_ask(question)
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001 — log server-side only
            print(
                f"[web] ask failed id={request_id}: "
                f"{type(exc).__name__}: {exc}"
            )
            self._send_json(
                502,
                {
                    "error": "upstream request failed",
                    "request_id": request_id,
                },
            )
            return
        finally:
            _ASK_SEMAPHORE.release()
        self._send_json(200, result)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[web] {self.address_string()} - {fmt % args}")


def main() -> int:
    try:
        token = resolve_auth_token()
    except RuntimeError as exc:
        print(f"[web] startup error: {exc}", file=sys.stderr)
        return 2
    if token is None:
        print(
            "[web] WARNING: authentication disabled (WEB_AUTH_DISABLED=1) — "
            "do not deploy like this in production"
        )
    else:
        print("[web] bearer auth enabled for /api/ask")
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
