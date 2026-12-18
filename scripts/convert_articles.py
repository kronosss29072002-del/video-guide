import json
from pathlib import Path

from app.processors.article_writer import ArticleWriter

INPUT_FILE = Path("data/articles/articles.json")
OUTPUT_DIR = Path("data/markdown")


def main():
    with INPUT_FILE.open(encoding="utf-8") as file:
        articles = json.load(file)

    writer = ArticleWriter(OUTPUT_DIR)
    success = 0
    failed = 0

    for article in articles:
        try:
            output_path = writer.save(article)
            success += 1
            print(f"[SUCCESS] {article['id']} -> {output_path.name}")
        except Exception as error:
            failed += 1
            print(f"[FAILED] {article.get('id')} -> {error}")

    print("\n========== SUMMARY ==========")
    print(f"Success: {success}")
    print(f"Failed: {failed}")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
