from typing import Any

import httpx


class ZendeskClient:
    """Fetches Help Center articles from Zendesk with cursor pagination.

    Responsibilities: talk to the source of data only.
    Content conversion (Markdown etc.) belongs elsewhere.
    """

    BASE_URL = "https://support.optisigns.com"
    ARTICLES_ENDPOINT = f"{BASE_URL}/api/v2/help_center/en-us/articles.json"
    FIELDS = ("id", "title", "body", "html_url", "updated_at")

    def __init__(self, timeout: float = 30.0, client: httpx.Client | None = None):
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "SupportKnowledgePipeline/1.0"},
        )

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> "ZendeskClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @staticmethod
    def _next_link(payload: dict[str, Any]) -> str | None:
        """Cursor pagination: follow links.next.

        Fallback to offset pagination (next_page) for responses
        that do not include a links object.
        """
        links = payload.get("links")
        if isinstance(links, dict):
            return links.get("next")
        return payload.get("next_page")

    def fetch_articles(self, target: int = 30) -> list[dict[str, Any]]:
        if target <= 0:
            raise ValueError("target must be greater than zero")

        articles_by_id: dict[int, dict[str, Any]] = {}
        next_url: str | None = self.ARTICLES_ENDPOINT
        # First request sets page size; later requests follow the
        # next URL, which already carries cursor/offset params.
        params: dict[str, Any] | None = {"page[size]": min(100, target)}
        seen_urls: set[str] = set()

        while next_url and len(articles_by_id) < target:
            if next_url in seen_urls:
                break  # guard against a pagination loop
            seen_urls.add(next_url)

            response = self.client.get(next_url, params=params)
            response.raise_for_status()
            payload = response.json()

            for article in payload.get("articles", []):
                article_id = article.get("id")
                if article_id is None:
                    continue
                if article_id not in articles_by_id:
                    articles_by_id[article_id] = {
                        field: article.get(field) for field in self.FIELDS
                    }
                if len(articles_by_id) >= target:
                    break

            next_url = self._next_link(payload)
            params = None
            print(f"Fetched: {len(articles_by_id)}/{target}")

        return list(articles_by_id.values())[:target]

    def fetch_article(self, article_id: int) -> dict[str, Any]:
        """Fetch a single help-center article by ID.

        Used for curated must-have articles (e.g. the YouTube how-to
        requested by the assignment's sanity check) that fall outside
        the newest-N listing window.
        """
        url = f"{self.BASE_URL}/api/v2/help_center/en-us/articles/{article_id}.json"
        response = self.client.get(url)
        response.raise_for_status()
        article = response.json().get("article")
        if not isinstance(article, dict) or article.get("id") is None:
            raise ValueError(f"article {article_id} not found in response")
        return {field: article.get(field) for field in self.FIELDS}
