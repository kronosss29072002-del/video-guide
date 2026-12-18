"""FileSearchStore lifecycle: create/reuse + persist the store name (4.2)."""

import json
from datetime import datetime, timezone

import httpx

from app.geministore.config import (
    API_BASE,
    EMBEDDING_MODEL,
    STATE_FILE,
    STORE_DISPLAY_NAME,
    get_client,
)


def create_or_load_store(client: httpx.Client | None = None):
    """Return (store_name, state_dict).

    Reuses the store recorded in state/gemini_store.json when it still
    exists remotely; if state is missing/stale (e.g. a fresh container),
    reuses the remote store with our display name; otherwise creates a
    fresh store and persists its name.
    """
    client = get_client(client)

    if STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state = {}
        if not isinstance(state, dict):
            state = {}
    else:
        state = {}

    r = client.get(f"{API_BASE}/fileSearchStores")
    r.raise_for_status()
    remote = r.json().get("fileSearchStores", [])
    by_name = {s.get("name") for s in remote}

    name = state.get("store_name")
    if name and name in by_name:
        return name, state

    # state lost (ephemeral container) -> adopt the existing remote store
    for store in remote:
        if store.get("displayName") == STORE_DISPLAY_NAME:
            state.update(
                {
                    "store_name": store["name"],
                    "display_name": STORE_DISPLAY_NAME,
                    "created_at": store.get("createTime"),
                    "model": state.get("model"),
                    "file_count": state.get("file_count"),
                }
            )
            save_state(state)
            return store["name"], state

    r = client.post(
        f"{API_BASE}/fileSearchStores",
        json={
            "displayName": STORE_DISPLAY_NAME,
            "embeddingModel": EMBEDDING_MODEL,
        },
    )
    r.raise_for_status()
    name = r.json()["name"]
    state = {
        "store_name": name,
        "display_name": STORE_DISPLAY_NAME,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": None,
        "file_count": None,
    }
    save_state(state)
    return name, state


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(state, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return state if isinstance(state, dict) else {}


def delete_store(store_name: str, client: httpx.Client | None = None) -> int:
    """Force-delete a store and all its documents (?force=true required)."""
    from app.geministore.uploader import delete_document, list_documents

    client = get_client(client)
    for doc in list_documents(store_name, client=client):
        delete_document(doc["name"], client=client)
    r = client.delete(f"{API_BASE}/{store_name}?force=true")
    return r.status_code
