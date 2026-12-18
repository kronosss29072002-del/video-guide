import json
from pathlib import Path

from app.scraper.curated import fetch_articles_with_curated
from app.scraper.zendesk_client import ZendeskClient

OUTPUT_DIR = Path("data/articles")
OUTPUT_FILE = OUTPUT_DIR / "articles.json"


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with ZendeskClient() as client:
        articles = fetch_articles_with_curated(client, target=30)
    if len(articles) < 30:
        raise RuntimeError(
            f"Expected at least 30 articles, got {len(articles)}"
        )
    OUTPUT_FILE.write_text(
        json.dumps(
            articles,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n========== SUMMARY ==========")
    print(f"Total articles: {len(articles)}")
    print(f"Output: {OUTPUT_FILE}")

    print("\nSample article:")
    sample = articles[0]
    print("ID:", sample.get("id"))
    print("Title:", sample.get("title"))
    print("URL:", sample.get("html_url"))
    print("Updated:", sample.get("updated_at"))
    print("Body length:", len(sample.get("body") or ""))


if __name__ == "__main__":
    main()
