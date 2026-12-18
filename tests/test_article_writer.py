from pathlib import Path

import pytest

from app.processors.article_writer import ArticleWriter


def make_article(**overrides):
    article = {
        "id": 123,
        "title": "How to Add a YouTube Video",
        "body": "<p>Step content</p>",
        "html_url": "https://support.optisigns.com/hc/en-us/articles/123",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    article.update(overrides)
    return article


def test_save_writes_header_and_body(tmp_path: Path):
    writer = ArticleWriter(tmp_path)

    output_path = writer.save(make_article())

    content = output_path.read_text(encoding="utf-8")
    assert output_path.name == "how-to-add-a-youtube-video-123.md"
    assert content.startswith("---\narticle_id: 123\n")
    assert 'title: "How to Add a YouTube Video"' in content
    assert "updated_at: 2026-01-01T00:00:00Z" in content
    assert "source: optisigns" in content
    assert "\n---\n\n# How to Add a YouTube Video\n" in content
    assert "Article URL: https://support.optisigns.com/hc/en-us/articles/123" in content
    assert "Step content" in content


def test_frontmatter_title_with_colon_is_quoted(tmp_path: Path):
    writer = ArticleWriter(tmp_path)

    output_path = writer.save(make_article(title="Setup: Basic Config"))

    content = output_path.read_text(encoding="utf-8")
    assert 'title: "Setup: Basic Config"' in content


def test_same_title_different_id_no_overwrite(tmp_path: Path):
    writer = ArticleWriter(tmp_path)

    first = writer.save(make_article(id=1))
    second = writer.save(make_article(id=2))

    assert first != second
    assert first.exists() and second.exists()


def test_missing_id_raises(tmp_path: Path):
    writer = ArticleWriter(tmp_path)

    with pytest.raises(ValueError, match="ID is missing"):
        writer.save(make_article(id=None))


def test_missing_metadata_raises(tmp_path: Path):
    writer = ArticleWriter(tmp_path)

    with pytest.raises(ValueError, match="missing metadata"):
        writer.save(make_article(title=""))


def test_empty_content_raises(tmp_path: Path):
    writer = ArticleWriter(tmp_path)

    with pytest.raises(ValueError, match="empty content"):
        writer.save(make_article(body="<nav></nav>"))


def test_slug_strips_accents(tmp_path: Path):
    writer = ArticleWriter(tmp_path)

    output_path = writer.save(
        make_article(title="Cách thêm màn hình mới", id=456)
    )

    assert output_path.name.startswith("cach-them-man-hinh-moi-456")
