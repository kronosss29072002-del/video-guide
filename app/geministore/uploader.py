"""Resumable upload of Markdown files into a Gemini FileSearchStore (4.3).

Protocol (probed live against the Generative Language API):
  1. POST {UPLOAD_BASE}/{store}:uploadToFileSearchStore with resumable
     start headers -> response header ``x-goog-upload-url``
  2. POST raw bytes to that URL with ``X-Goog-Upload-Command: upload,
     finalize`` (single chunk; our .md files are far below chunk size)
  3. Poll the returned operation until ``done``

Documents land in STATE_ACTIVE immediately after the operation completes;
``wait_until_ready`` re-checks the document list for the 4.4 status report.
"""

from __future__ import annotations

import mimetypes
import time
from pathlib import Path

import httpx

from app.geministore.chunking import CHUNKING_CONFIG
from app.geministore.config import API_BASE, UPLOAD_BASE, get_client

POLL_INTERVAL = 2.0
INIT_TIMEOUT = 60.0
UPLOAD_TIMEOUT = 120.0
LIST_TIMEOUT = 30.0


def _mime_for(path: Path) -> str:
    if path.suffix.lower() == ".md":
        return "text/markdown"
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def _metadata_payload(metadata: dict | None) -> list[dict] | None:
    """Convert a plain dict to the API's CustomMetadata list shape."""
    if not metadata:
        return None
    return [
        {"key": str(key), "stringValue": str(value)}
        for key, value in metadata.items()
        if value is not None
    ]


def _init_upload(
    client: httpx.Client,
    store_name: str,
    display_name: str,
    size: int,
    mime: str,
    metadata: dict | None = None,
) -> str:
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(size),
        "X-Goog-Upload-Header-Content-Type": mime,
        "X-Goog-Upload-File-Name": display_name,
    }
    body: dict = {
        "displayName": display_name,
        "mimeType": mime,
        "chunkingConfig": CHUNKING_CONFIG,
    }
    meta = _metadata_payload(metadata)
    if meta:
        body["customMetadata"] = meta
    response = client.post(
        f"{UPLOAD_BASE}/{store_name}:uploadToFileSearchStore",
        headers=headers,
        json=body,
        timeout=INIT_TIMEOUT,
    )
    response.raise_for_status()
    upload_url = response.headers.get("x-goog-upload-url") or response.headers.get(
        "X-Goog-Upload-URL"
    )
    if not upload_url:
        raise RuntimeError(f"missing x-goog-upload-url for {display_name}")
    return upload_url


def _upload_bytes(client: httpx.Client, upload_url: str, data: bytes) -> dict:
    headers = {
        "X-Goog-Upload-Command": "upload, finalize",
        "X-Goog-Upload-Offset": "0",
        "Content-Length": str(len(data)),
    }
    response = client.post(
        upload_url, headers=headers, content=data, timeout=UPLOAD_TIMEOUT
    )
    response.raise_for_status()
    status = (response.headers.get("x-goog-upload-status") or "").lower()
    if status and status != "final":
        raise RuntimeError(f"upload ended with status {status!r}")
    return response.json()


def _wait_operation(
    client: httpx.Client, operation: dict, timeout: float = 180.0
) -> dict:
    deadline = time.monotonic() + timeout
    while not operation.get("done"):
        if time.monotonic() > deadline:
            name = operation.get("name", "?")
            raise TimeoutError(f"operation {name} not done after {timeout}s")
        time.sleep(POLL_INTERVAL)
        name = operation.get("name")
        if not name:
            raise RuntimeError("operation has no name to poll")
        response = client.get(f"{API_BASE}/{name}", timeout=LIST_TIMEOUT)
        response.raise_for_status()
        operation = response.json()
    if operation.get("error"):
        raise RuntimeError(f"upload operation failed: {operation['error']}")
    return operation


def upload_bytes(
    client: httpx.Client,
    store_name: str,
    filename: str,
    data: bytes,
    metadata: dict | None = None,
) -> str:
    """Upload raw Markdown bytes; return the remote document name."""
    mime = "text/markdown" if filename.lower().endswith(".md") else "application/octet-stream"
    upload_url = _init_upload(
        client, store_name, filename, len(data), mime, metadata=metadata
    )
    operation = _upload_bytes(client, upload_url, data)
    operation = _wait_operation(client, operation)
    document = (operation.get("response") or {}).get("documentName")
    return document or filename


def upload_one(client: httpx.Client, store_name: str, path: Path) -> str:
    """Upload a single file from disk; return the remote document name."""
    return upload_bytes(
        client, store_name, path.name, path.read_bytes()
    )


def upload_markdown_files(
    store_name: str,
    md_dir,
    client: httpx.Client | None = None,
    skip_filenames=None,
    on_file_uploaded=None,
    progress=print,
) -> list[tuple[str, str]]:
    """Upload every ``*.md`` under *md_dir*, skipping already-tracked names.

    *on_file_uploaded(filename, document_name)* fires after each success so
    the caller can persist resume state crash-safely.
    Returns ``[(filename, document_name), ...]`` for files uploaded now.
    """
    client = get_client(client)
    paths = sorted(Path(md_dir).glob("*.md"))
    if not paths:
        raise ValueError(f"no .md files found in {md_dir}")
    skip = set(skip_filenames or ())
    uploaded: list[tuple[str, str]] = []
    for path in paths:
        if path.name in skip:
            if progress:
                progress(f"  skip {path.name} (already uploaded)")
            continue
        document = upload_one(client, store_name, path)
        uploaded.append((path.name, document))
        if on_file_uploaded:
            on_file_uploaded(path.name, document)
        if progress:
            progress(f"  uploaded {path.name} -> {document}")
    return uploaded


def delete_document(
    document_name: str, client: httpx.Client | None = None
) -> int:
    """Force-delete one document (required before deleting a store, and
    used when replacing an updated article)."""
    client = get_client(client)
    response = client.delete(
        f"{API_BASE}/{document_name}?force=true", timeout=LIST_TIMEOUT
    )
    return response.status_code


def list_documents(
    store_name: str, client: httpx.Client | None = None
) -> list[dict]:
    """List every document in the store.

    The API paginates at 10/page and rejects pageSize overrides (400) —
    only ``nextPageToken`` works, so we follow it to exhaustion.
    """
    client = get_client(client)
    documents: list[dict] = []
    page_token: str | None = None
    while True:
        params = {"pageToken": page_token} if page_token else None
        response = client.get(
            f"{API_BASE}/{store_name}/documents",
            params=params,
            timeout=LIST_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()
        documents.extend(data.get("documents", []))
        page_token = data.get("nextPageToken")
        if not page_token:
            return documents


def wait_until_ready(
    store_name: str,
    client: httpx.Client | None = None,
    expected_count: int | None = None,
    timeout: float = 300.0,
    progress=print,
) -> tuple[list[dict], dict[str, int]]:
    """Poll documents until every one is STATE_ACTIVE (and count matches).

    Returns ``(documents, state_counts)`` — the 4.4 status report.
    """
    client = get_client(client)
    deadline = time.monotonic() + timeout
    while True:
        documents = list_documents(store_name, client=client)
        counts: dict[str, int] = {}
        for doc in documents:
            state = doc.get("state") or "STATE_UNSPECIFIED"
            counts[state] = counts.get(state, 0) + 1
        active = counts.get("STATE_ACTIVE", 0)
        total = len(documents)
        enough = expected_count is None or total >= expected_count
        ready = enough and total > 0 and active == total
        if progress:
            progress(f"      documents: total={total} states={counts}")
        if ready:
            return documents, counts
        if time.monotonic() > deadline:
            raise TimeoutError(
                f"documents not ready after {timeout}s "
                f"(total={total}, expected>={expected_count}, states={counts})"
            )
        time.sleep(POLL_INTERVAL)
