"""Query a Gemini FileSearchStore via the Interactions API (4.6).

Live-probed payload shape (camelCase tools rejected; snake_case works):
    POST /v1beta/interactions
    {"model", "input", "system_instruction",
     "tools": [{"type": "file_search", "file_search_store_names": [...]}]}

504 deadline errors are transient (observed ~50% on cold queries) —
retried with linear backoff. Citations arrive as ``file_citation``
annotations on text content blocks and include a source snippet.
"""

from __future__ import annotations

import time

import httpx

from app.geministore.config import API_BASE, get_client, get_model
from app.prompts import ASSISTANT_INSTRUCTIONS

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3
QUERY_TIMEOUT = 150.0


def build_interaction_payload(
    question: str,
    store_name: str,
    model: str | None = None,
    system_instruction: str | None = None,
) -> dict:
    """Exact JSON body for POST /interactions — kept pure for unit tests."""
    return {
        "model": model or get_model(),
        "input": question,
        "system_instruction": system_instruction or ASSISTANT_INSTRUCTIONS,
        "tools": [
            {"type": "file_search", "file_search_store_names": [store_name]}
        ],
    }


def ask(
    question: str,
    store_name: str,
    client: httpx.Client | None = None,
    model: str | None = None,
    system_instruction: str | None = None,
    max_attempts: int = MAX_ATTEMPTS,
) -> dict:
    """Run one File Search query; returns the raw interaction JSON.

    Raises ValueError on empty inputs, httpx.HTTPStatusError on
    non-retryable HTTP errors, RuntimeError if all attempts fail.
    """
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be a non-empty string")
    if not isinstance(store_name, str) or not store_name.strip():
        raise ValueError("store_name must be a non-empty string")
    client = get_client(client)
    payload = build_interaction_payload(
        question,
        store_name,
        model=model,
        system_instruction=system_instruction,
    )
    for attempt in range(1, max_attempts + 1):
        try:
            response = client.post(
                f"{API_BASE}/interactions",
                json=payload,
                timeout=QUERY_TIMEOUT,
            )
        except httpx.HTTPError:
            if attempt == max_attempts:
                raise
            time.sleep(2 * attempt)
            continue
        if response.status_code == 200:
            return response.json()
        if response.status_code in RETRYABLE_STATUS and attempt < max_attempts:
            time.sleep(2 * attempt)
            continue
        response.raise_for_status()
    raise RuntimeError(f"interactions failed after {max_attempts} attempts")


def answer_text(response: dict) -> str:
    """Concatenate every model_output text block."""
    parts: list[str] = []
    for step in response.get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for block in step.get("content") or []:
            if block.get("type") == "text":
                parts.append(block.get("text") or "")
    return "\n".join(parts).strip()


def extract_citations(response: dict) -> list[dict]:
    """Collect file_citation annotations (file_name + source snippet)."""
    citations: list[dict] = []
    for step in response.get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for block in step.get("content") or []:
            for annotation in block.get("annotations") or []:
                if annotation.get("type") == "file_citation":
                    citations.append(
                        {
                            "file_name": annotation.get("file_name"),
                            "source": annotation.get("source"),
                            "document_uri": annotation.get("document_uri"),
                        }
                    )
    return citations
