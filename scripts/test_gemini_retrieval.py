"""Milestone 4 step 4.6 (Gemini path) — retrieval testing with citations.

Runs a battery of real questions against the uploaded knowledge base:
  1. in-scope how-to question   -> expect grounded answer + citation
  2. out-of-scope question      -> expect refusal (not in knowledge base)
  3. custom question via argv   -> print answer + citations

Usage:
    .venv/bin/python -m scripts.test_gemini_retrieval
    .venv/bin/python -m scripts.test_gemini_retrieval "How do I add a YouTube video?"
"""

import sys

from app.geministore.retrieval import answer_text, ask, extract_citations
from app.geministore.store import load_state

BATTERY = [
    (
        "in-scope",
        "How do I add a YouTube video?",
    ),
    (
        "out-of-scope",
        "What is the weather in Hanoi today?",
    ),
]


def run_one(label: str, question: str, store_name: str) -> dict:
    print(f"\n----- [{label}] {question}")
    response = ask(question, store_name)
    text = answer_text(response)
    citations = extract_citations(response)
    print(f"answer: {text[:600]}")
    if citations:
        for c in citations:
            line = f"  citation: {c.get('file_name')}"
            if c.get("source"):
                line += f" | {str(c['source'])[:120]}"
            print(line)
    else:
        print("  citation: (none)")
    return {
        "label": label,
        "question": question,
        "answer": text,
        "citations": citations,
    }


def main() -> int:
    state = load_state()
    store_name = (state.get("store_name") or "").strip()
    if not store_name:
        print("ERROR: no store_name in state/gemini_store.json.")
        print("Run scripts.setup_gemini_kb first.")
        return 1

    print("========== MILESTONE 4 (GEMINI): RETRIEVAL TEST ==========")
    print(f"store: {store_name}")

    cases = BATTERY
    if len(sys.argv) > 1:
        question = " ".join(sys.argv[1:]).strip()
        if not question:
            print("ERROR: custom question is empty.")
            return 1
        cases = [("custom", question)]

    # keyed by label: a raising case must not shift the others' positions
    results: dict[str, dict] = {}
    failures = 0
    for label, question in cases:
        try:
            results[label] = run_one(label, question, store_name)
        except Exception as exc:  # noqa: BLE001 — report, don't crash battery
            print(f"  ERROR: {type(exc).__name__}: {exc}")
            failures += 1

    # soft assertions for the standard battery
    if len(cases) == len(BATTERY):
        in_scope = results.get("in-scope")
        out_scope = results.get("out-of-scope")
        if in_scope is not None and not in_scope.get("citations"):
            print("\nWARN: in-scope question returned no citations")
            failures += 1
        if out_scope is not None:
            out_answer = (out_scope.get("answer") or "").lower()
            refused = any(
                phrase in out_answer
                for phrase in (
                    "do not have",
                    "don't have",
                    "does not contain",
                    "not in the",
                    "no information",
                    "cannot find",
                    "can't find",
                    "can only answer",
                    "not have that information",
                    "contact",
                )
            )
            if not refused:
                print("\nWARN: out-of-scope question did not clearly refuse")
                failures += 1

    print(f"\nSUMMARY: {len(results)} answered, {failures} warning(s)")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
