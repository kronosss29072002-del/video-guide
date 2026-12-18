import httpx

BASE_URL = "https://support.optisigns.com"
ENDPOINT = f"{BASE_URL}/api/v2/help_center/en-us/articles.json"


def main():
    response = httpx.get(
        ENDPOINT,
        params={"per_page": 5},
        timeout=20,
        follow_redirects=True,
    )
    print("HTTP Status:", response.status_code)
    response.raise_for_status()
    payload = response.json()
    articles = payload.get("articles", [])
    print("Total fetched:", len(articles))
    for article in articles:
        print({
            "id": article.get("id"),
            "title": article.get("title"),
            "url": article.get("html_url"),
            "updated_at": article.get("updated_at"),
        })

    # Milestone: đọc HTML body của một article
    if articles:
        first = articles[0]
        body = first.get("body") or ""
        print("\n--- Body of first article ---")
        print("article id:", first.get("id"))
        print("body length:", len(body))
        print("body preview:", body[:300])


if __name__ == "__main__":
    main()
