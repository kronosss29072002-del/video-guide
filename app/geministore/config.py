"""Gemini File Search (knowledge base) config.

Uses raw httpx against the Generative Language REST API. The official
google-genai SDK proved unreliable in this environment (SSL/read
timeouts on calls that raw httpx completes in <1s), so the pipeline
speaks REST directly.
"""

import os
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"
STATE_DIR = PROJECT_ROOT / "state"
STATE_FILE = STATE_DIR / "gemini_store.json"
LOG_DIR = PROJECT_ROOT / "logs"

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
UPLOAD_BASE = "https://generativelanguage.googleapis.com/upload/v1beta"

DEFAULT_MODEL = "models/gemini-3.5-flash-lite"
EMBEDDING_MODEL = "models/gemini-embedding-2"
STORE_DISPLAY_NAME = "optisigns-support-knowledge"

# keys where an explicit .env value overrides the shell
_FORCE_KEYS = ("GEMINI_API_KEY", "GEMINI_MODEL")


def load_env() -> None:
    """Parse .env (KEY=VALUE lines, # comments, optional export prefix)."""
    if not ENV_FILE.exists():
        return
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if value[:1] in ('"', "'"):
            quote = value[0]
            end = value.find(quote, 1)
            value = value[1:end] if end != -1 else value.strip(quote)
        else:
            hash_idx = value.find(" #")
            if hash_idx != -1:
                value = value[:hash_idx]
            value = value.strip()
        if not key:
            continue
        if key in _FORCE_KEYS:
            os.environ[key] = value
        else:
            os.environ.setdefault(key, value)


def get_api_key() -> str:
    """Return the Gemini API key.

    Accepts GEMINI_API_KEY (preferred) or API_KEY (the generic name used
    in the assignment's docker example). Rejects empty / placeholder
    values from .env.sample.
    """
    load_env()
    key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("API_KEY") or "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Copy .env.sample to .env "
            "and add your Google AI Studio key (or pass -e API_KEY=...)."
        )
    if key in ("AIza...", "sk-...") or key.endswith("..."):
        raise RuntimeError(
            "GEMINI_API_KEY in .env is still the placeholder. "
            "Replace it with your real key from https://aistudio.google.com/apikey"
        )
    return key


def get_model() -> str:
    load_env()
    return os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL


def get_client(client: httpx.Client | None = None, timeout: float = 120.0):
    """Return an httpx client tagged with the API key.

    Only the auth header is a client default — Content-Type is set per
    request (json= for JSON calls, explicit for resumable init, absent
    for the raw-byte finalize POST).
    """
    if client is not None:
        return client
    return httpx.Client(
        timeout=timeout,
        headers={"x-goog-api-key": get_api_key()},
    )
