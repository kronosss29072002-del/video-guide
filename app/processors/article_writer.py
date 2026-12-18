import json
import re
import unicodedata
from pathlib import Path

from app.processors.markdown_converter import MarkdownConverter


class ArticleWriter:
    """Writes one Markdown file per article.

    Responsibility: validate article metadata, compose the document
    (YAML frontmatter + title H1 + Article URL + body) and persist it.
    Frontmatter carries provenance for future incremental sync.
    """

    def __init__(self, output_dir: Path):
        self.output_dir = Path(output_dir)
        self.converter = MarkdownConverter()

    def render(self, article: dict) -> tuple[str, str]:
        """Compose (filename, markdown content) for one article.

        Pure apart from the converter: lets the delta sync hash the exact
        content that would be uploaded without touching disk first.
        """
        article_id = article.get("id")
        title = article.get("title")
        html = article.get("body") or ""
        url = article.get("html_url")
        updated_at = article.get("updated_at") or ""

        if article_id is None:
            raise ValueError("Article ID is missing")
        if not title or not url:
            raise ValueError(f"Article {article_id} has missing metadata")

        markdown_body = self.converter.convert(html)
        if not markdown_body.strip():
            raise ValueError(f"Article {article_id} has empty content")

        # slug + id: same-title articles never overwrite each other
        filename = f"{self._slugify(title)}-{article_id}.md"
        frontmatter = (
            "---\n"
            f"article_id: {article_id}\n"
            f"title: {json.dumps(title, ensure_ascii=False)}\n"
            f"updated_at: {updated_at}\n"
            "source: optisigns\n"
            "---\n\n"
        )
        header = f"{frontmatter}# {title}\n\nArticle URL: {url}\n\n"
        return filename, header + markdown_body

    def save(self, article: dict) -> Path:
        filename, content = self.render(article)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output_path = self.output_dir / filename
        output_path.write_text(content, encoding="utf-8")
        return output_path

    @staticmethod
    def _slugify(title: str) -> str:
        text = (
            unicodedata.normalize("NFKD", title)
            .encode("ascii", "ignore")
            .decode("ascii")
        )
        text = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower())
        text = re.sub(r"-{2,}", "-", text).strip("-")
        return (text or "article")[:80].strip("-")
