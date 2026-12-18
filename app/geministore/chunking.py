"""Chunking configuration + local chunk-count estimate.

Gemini File Search chunks documents server-side with a whitespace
algorithm. We pin the strategy explicitly at upload time so it is
reproducible:

    max_tokens_per_chunk = 400
    max_overlap_tokens   = 50

The API does not expose the actual number of chunks it created for a
document (there is no chunks endpoint on the public REST API), so for
the "files and chunks embedded" log line we compute a deterministic
estimate locally using the same sliding-window parameters. The estimate
approximates a token as a whitespace-separated word.
"""

from __future__ import annotations

MAX_TOKENS_PER_CHUNK = 400
MAX_OVERLAP_TOKENS = 50

CHUNKING_CONFIG = {
    "whiteSpaceConfig": {
        "maxTokensPerChunk": MAX_TOKENS_PER_CHUNK,
        "maxOverlapTokens": MAX_OVERLAP_TOKENS,
    }
}


def estimate_chunks(
    text: str,
    max_tokens: int = MAX_TOKENS_PER_CHUNK,
    overlap: int = MAX_OVERLAP_TOKENS,
) -> int:
    """Sliding-window chunk count over whitespace tokens.

    Returns 0 for empty/whitespace-only text, 1 for text that fits in a
    single chunk, and otherwise counts windows stepping by
    (max_tokens - overlap).
    """
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if overlap < 0 or overlap >= max_tokens:
        raise ValueError("overlap must be in [0, max_tokens)")
    tokens = text.split()
    if not tokens:
        return 0
    if len(tokens) <= max_tokens:
        return 1
    stride = max_tokens - overlap
    count = 0
    start = 0
    total = len(tokens)
    while start < total:
        count += 1
        if start + max_tokens >= total:
            break
        start += stride
    return count


def chunk_stats(texts: list[str]) -> dict:
    """Summarize files + estimated chunks for a batch of documents."""
    return {
        "files": len(texts),
        "estimated_chunks": sum(estimate_chunks(t) for t in texts),
        "max_tokens_per_chunk": MAX_TOKENS_PER_CHUNK,
        "max_overlap_tokens": MAX_OVERLAP_TOKENS,
    }
