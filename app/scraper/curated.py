"""Curated must-have articles for the sanity check question.

The newest-30 listing window does not include the YouTube how-to articles
(the assignment's sample question is "How do I add a YouTube video?"), so
we always fetch these by ID in addition to the newest N.
"""

from typing import Any

CURATED_ARTICLE_IDS = (
    360051014713,  # How to Use YouTube with OptiSigns
    360059386254,  # How to Use the YouTube Playlist App with OptiSigns
)


def fetch_articles_with_curated(client, target: int = 30) -> list[dict[str, Any]]:
    """Fetch the newest ``target`` articles plus any missing curated ones."""
    articles = list(client.fetch_articles(target=target))
    seen = {article.get("id") for article in articles}
    for article_id in CURATED_ARTICLE_IDS:
        if article_id in seen:
            continue
        articles.append(client.fetch_article(article_id))
        seen.add(article_id)
    return articles
