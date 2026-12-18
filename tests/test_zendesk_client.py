import httpx
import pytest

from app.scraper.zendesk_client import ZendeskClient


def make_client(handler) -> ZendeskClient:
    transport = httpx.MockTransport(handler)
    return ZendeskClient(client=httpx.Client(transport=transport))


def article_payload(articles, next_link=None):
    payload = {"articles": articles}
    if next_link is not None:
        payload["links"] = {"next": next_link, "prev": None}
    return payload


def test_target_must_be_positive():
    with pytest.raises(ValueError):
        ZendeskClient(client=httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"articles": []})
        ))).fetch_articles(target=0)


def test_cursor_pagination_and_dedup():
    page1_articles = [{"id": i, "title": f"T{i}", "body": "b", "html_url": "u", "updated_at": "t"} for i in (1, 2)]
    page2_articles = [
        {"id": 2, "title": "dup", "body": "b", "html_url": "u", "updated_at": "t"},
        {"id": 3, "title": "T3", "body": "b", "html_url": "u", "updated_at": "t"},
        {"id": 4, "title": "T4", "body": "b", "html_url": "u", "updated_at": "t"},
    ]
    requests_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))
        if "cursor1" in str(request.url):
            return httpx.Response(200, json=article_payload(page2_articles))
        return httpx.Response(
            200,
            json=article_payload(
                page1_articles,
                next_link="https://support.optisigns.com/api/v2/help_center/en-us/articles.json?page%5Bafter%5D=cursor1",
            ),
        )

    client = make_client(handler)
    articles = client.fetch_articles(target=3)

    assert [a["id"] for a in articles] == [1, 2, 3]
    assert len(requests_seen) == 2


def test_keeps_only_required_fields():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=article_payload(
                [{"id": 1, "title": "T", "body": "b", "html_url": "u",
                  "updated_at": "t", "author_id": 99, "draft": False}]
            ),
        )

    articles = make_client(handler).fetch_articles(target=1)
    assert set(articles[0].keys()) == set(ZendeskClient.FIELDS)


def test_offset_fallback_when_links_missing():
    def handler(request: httpx.Request) -> httpx.Response:
        if "page=2" in str(request.url):
            return httpx.Response(200, json={"articles": [{"id": 2, "title": "T2", "body": "b", "html_url": "u", "updated_at": "t"}], "next_page": None})
        return httpx.Response(
            200,
            json={
                "articles": [{"id": 1, "title": "T1", "body": "b", "html_url": "u", "updated_at": "t"}],
                "next_page": "https://support.optisigns.com/api/v2/help_center/en-us/articles.json?page=2",
            },
        )

    articles = make_client(handler).fetch_articles(target=2)
    assert [a["id"] for a in articles] == [1, 2]


def test_http_error_propagates():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    client = make_client(handler)
    with pytest.raises(httpx.HTTPStatusError):
        client.fetch_articles(target=1)


def test_fetch_article_returns_required_fields():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/articles/360051014713.json")
        return httpx.Response(
            200,
            json={
                "article": {
                    "id": 360051014713,
                    "title": "How to Use YouTube with OptiSigns",
                    "body": "<p>body</p>",
                    "html_url": "https://support.optisigns.com/hc/en-us/articles/360051014713",
                    "updated_at": "2026-11-25T18:07:32Z",
                    "author_id": 99,
                }
            },
        )

    article = make_client(handler).fetch_article(360051014713)
    assert set(article.keys()) == set(ZendeskClient.FIELDS)
    assert article["id"] == 360051014713
    assert article["title"] == "How to Use YouTube with OptiSigns"


def test_fetch_article_not_found_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "RecordNotFound"})

    with pytest.raises(httpx.HTTPStatusError):
        make_client(handler).fetch_article(999)


def test_fetch_article_missing_payload_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    with pytest.raises(ValueError, match="not found"):
        make_client(handler).fetch_article(1)
