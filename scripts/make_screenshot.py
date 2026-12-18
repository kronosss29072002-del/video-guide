"""Render a real assistant answer + citations and screenshot it.

Runs the assignment's sanity question against the Gemini File Search
store, builds a small chat-style HTML page from the actual answer and
citations, then captures it with headless Chrome.

Usage:
    .venv/bin/python -m scripts.make_screenshot
Outputs:
    docs/screenshot.html  (page source)
    docs/screenshot.png   (deliverable screenshot)
"""

from __future__ import annotations

import html
import re
import subprocess
from pathlib import Path

from app.geministore.retrieval import answer_text, ask, extract_citations
from app.geministore.store import load_state

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = PROJECT_ROOT / "docs"
QUESTION = "How do I add a YouTube video?"
STORE_META_RE = re.compile(
    r"Article URL:\s*(https?://\S+)", re.IGNORECASE
)


def _md_to_html(text: str) -> str:
    """Tiny Markdown renderer for bullets/bold/links (no extra deps)."""
    escaped = html.escape(text)
    escaped = re.sub(
        r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped
    )
    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        r'<a href="\2" target="_blank">\1</a>',
        escaped,
    )
    lines = []
    in_list = False
    for raw in escaped.splitlines():
        line = raw.strip()
        if line.startswith(("* ", "- ")):
            if not in_list:
                lines.append("<ul>")
                in_list = True
            lines.append(f"<li>{line[2:].strip()}</li>")
            continue
        if in_list:
            lines.append("</ul>")
            in_list = False
        if not line:
            continue
        if line.startswith("### "):
            lines.append(f"<h3>{line[4:]}</h3>")
        elif line.startswith("## "):
            lines.append(f"<h2>{line[3:]}</h2>")
        else:
            lines.append(f"<p>{line}</p>")
    if in_list:
        lines.append("</ul>")
    return "\n".join(lines)


def _article_urls_from_citations(citations: list[dict]) -> list[str]:
    """Extract Article URL: lines from the cited document snippets."""
    urls: list[str] = []
    for citation in citations:
        source = citation.get("source") or ""
        for match in STORE_META_RE.finditer(source):
            url = match.group(1).rstrip(").,];")
            if url not in urls:
                urls.append(url)
    return urls[:3]


def build_html(question: str, answer: str, citations: list[dict], urls: list[str]) -> str:
    source_files: list[str] = []
    for citation in citations:
        name = citation.get("file_name")
        if name and name not in source_files:
            source_files.append(name)

    article_items = "\n".join(
        f'<li><a href="{html.escape(u)}" target="_blank">{html.escape(u)}</a></li>'
        for u in urls
    )
    source_items = "\n".join(
        f"<li>{html.escape(name)}</li>" for name in source_files[:3]
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>OptiBot — sanity check</title>
<style>
  :root {{ color-scheme: light; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 32px 24px;
    background: #f4f6fb;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    color: #1c2430;
  }}
  .window {{
    max-width: 860px; margin: 0 auto;
    background: #ffffff; border-radius: 16px;
    box-shadow: 0 12px 40px rgba(20, 30, 60, .12);
    overflow: hidden; border: 1px solid #e3e8f2;
  }}
  .topbar {{
    display: flex; align-items: center; gap: 10px;
    padding: 14px 20px; background: #0f172a; color: #fff;
    font-size: 14px; font-weight: 600;
  }}
  .dot {{ width: 10px; height: 10px; border-radius: 50%; display: inline-block; }}
  .dot.r {{ background: #ff5f56; }} .dot.y {{ background: #ffbd2e; }} .dot.g {{ background: #27c93f; }}
  .topbar .title {{ margin-left: 8px; }}
  .topbar .badge {{
    margin-left: auto; font-weight: 500; font-size: 12px;
    background: #1e293b; color: #cbd5e1; padding: 4px 10px; border-radius: 999px;
  }}
  .chat {{ padding: 24px 24px 8px; }}
  .msg {{ display: flex; margin-bottom: 18px; gap: 12px; }}
  .avatar {{
    width: 34px; height: 34px; border-radius: 10px; flex: none;
    display: flex; align-items: center; justify-content: center;
    font-weight: 700; font-size: 14px; color: #fff; background: #2563eb;
  }}
  .avatar.user {{ background: #64748b; }}
  .bubble {{
    padding: 12px 16px; border-radius: 14px; max-width: 680px;
    font-size: 15px; line-height: 1.55;
  }}
  .user .bubble {{ background: #e8eefc; }}
  .bot .bubble {{ background: #f8fafc; border: 1px solid #e2e8f0; }}
  .bot .bubble p {{ margin: 8px 0; }}
  .bot .bubble ul {{ margin: 8px 0; padding-left: 20px; }}
  .bot .bubble li {{ margin: 5px 0; }}
  .bot .bubble a {{ color: #1d4ed8; word-break: break-all; }}
  .citations {{
    margin-top: 12px; padding-top: 10px; border-top: 1px dashed #cbd5e1;
    font-size: 13px; color: #475569;
  }}
  .citations .label {{
    text-transform: uppercase; letter-spacing: .04em;
    font-size: 11px; font-weight: 700; color: #64748b; margin-bottom: 6px;
  }}
  .citations ol {{ margin: 0; padding-left: 18px; }}
  .citations li {{ margin: 4px 0; word-break: break-all; }}
  .citations a {{ color: #1d4ed8; }}
  .footer {{
    padding: 10px 24px 16px; font-size: 12px; color: #64748b;
    display: flex; justify-content: space-between;
  }}
</style>
</head>
<body>
  <div class="window">
    <div class="topbar">
      <span class="dot r"></span><span class="dot y"></span><span class="dot g"></span>
      <span class="title">OptiBot — OptiSigns Support Assistant</span>
      <span class="badge">Gemini File Search</span>
    </div>
    <div class="chat">
      <div class="msg user">
        <div class="avatar user">You</div>
        <div class="bubble">{html.escape(question)}</div>
      </div>
      <div class="msg bot">
        <div class="avatar">OB</div>
        <div class="bubble">
          {_md_to_html(answer)}
          <div class="citations">
            <div class="label">Citations</div>
            <ol>{article_items if article_items else "<li>(no Article URL found)</li>"}</ol>
            <div class="label" style="margin-top:8px">Source documents</div>
            <ol>{source_items}</ol>
          </div>
        </div>
      </div>
    </div>
    <div class="footer">
      <span>Question: {html.escape(question)}</span>
      <span>Answered only from uploaded docs · max 5 bullets · up to 3 Article URLs</span>
    </div>
  </div>
</body>
</html>
"""


def main() -> int:
    state = load_state()
    store_name = (state.get("store_name") or "").strip()
    if not store_name:
        print("ERROR: no store_name in state/gemini_store.json")
        return 1
    response = ask(QUESTION, store_name)
    answer = answer_text(response)
    citations = extract_citations(response)
    urls = _article_urls_from_citations(citations)

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    html_path = DOCS_DIR / "screenshot.html"
    png_path = DOCS_DIR / "screenshot.png"
    html_path.write_text(
        build_html(QUESTION, answer, citations, urls), encoding="utf-8"
    )
    print(f"answer:\n{answer}\n")
    print(f"citations: {len(citations)}; article urls: {len(urls)}")
    for url in urls:
        print("  url:", url)

    if not urls:
        print("WARN: no Article URL found in citations; screenshot will show none")

    chrome = "/usr/bin/google-chrome"
    subprocess.run(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--window-size=1000,720",
            f"--screenshot={png_path}",
            html_path.as_uri(),
        ],
        check=True,
    )
    print(f"wrote {html_path.relative_to(PROJECT_ROOT)}")
    print(f"wrote {png_path.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
