from app.processors.markdown_converter import MarkdownConverter


def test_preserves_heading():
    html = "<h2>Getting Started</h2>"

    result = MarkdownConverter().convert(html)

    assert "## Getting Started" in result


def test_preserves_relative_links():
    html = '<a href="../guide/setup">Setup Guide</a>'

    result = MarkdownConverter().convert(html)

    assert "[Setup Guide](../guide/setup)" in result


def test_removes_navigation():
    html = """
    <nav>Navigation menu</nav>
    <h1>Main Content</h1>
    """

    result = MarkdownConverter().convert(html)

    assert "Navigation menu" not in result
    assert "# Main Content" in result


def test_preserves_code():
    html = """
    <pre><code>
    print("hello")
    </code></pre>
    """

    result = MarkdownConverter().convert(html)

    assert 'print("hello")' in result
    assert "```" in result


def test_code_language_from_class():
    html = '<pre><code class="language-python">x = 1</code></pre>'

    result = MarkdownConverter().convert(html)

    assert "```python" in result
    assert "x = 1" in result


def test_preserves_image_alt_and_src():
    html = '<img src="https://example.com/pic.png" alt="Dashboard screenshot">'

    result = MarkdownConverter().convert(html)

    assert "![Dashboard screenshot](https://example.com/pic.png)" in result


def test_nested_lists():
    html = """
    <ul>
      <li>Outer
        <ul><li>Inner one</li><li>Inner two</li></ul>
      </li>
    </ul>
    """

    result = MarkdownConverter().convert(html)

    assert "Outer" in result
    assert "Inner one" in result
    assert "Inner two" in result


def test_iframe_becomes_link():
    html = '<iframe src="https://www.youtube.com/embed/abc123" title="Demo video"></iframe>'

    result = MarkdownConverter().convert(html)

    assert "[Demo video](https://www.youtube.com/embed/abc123)" in result


def test_broken_html_does_not_crash():
    html = "<h2>Unclosed heading<p>Broken <b>markup"

    result = MarkdownConverter().convert(html)

    assert "Unclosed heading" in result
    assert "Broken" in result


def test_empty_html_returns_empty():
    assert MarkdownConverter().convert("") == ""
    assert MarkdownConverter().convert("   \n  ") == ""


def test_vietnamese_utf8():
    html = "<h2>Cách thêm video YouTube</h2><p>Nhấn vào nút Thêm màn hình.</p>"

    result = MarkdownConverter().convert(html)

    assert "## Cách thêm video YouTube" in result
    assert "Thêm màn hình" in result


def test_removes_related_articles_section():
    html = """
    <p>For additional help with Trash.</p>
    <hr>
    <p><a name="RelatedArticles"></a></p>
    <h2 id="h_01">Related Articles</h2>
    <ul>
      <li><a href="https://example.com/a?ref=related">Other article</a></li>
    </ul>
    """

    result = MarkdownConverter().convert(html)

    assert "Related Articles" not in result
    assert "Other article" not in result
    assert "For additional help with Trash." in result
    assert not result.rstrip().endswith("---")


def test_toc_anchor_target_preserved():
    html = """
    <ul><li><a href="#Setup">Setup</a></li></ul>
    <p><a name="Setup"></a></p>
    <h2>Setup Steps</h2>
    <p>content</p>
    """

    result = MarkdownConverter().convert(html)

    assert "[Setup](#Setup)" in result
    assert '## Setup Steps <a id="Setup"></a>' in result


def test_heading_self_link_anchor_injected():
    html = '<h2 id="user-content-x">The Basics<a href="#the-short-version"></a></h2>'

    result = MarkdownConverter().convert(html)

    assert '## The Basics <a id="the-short-version"></a>' in result


def test_image_inside_table_cell_kept():
    html = (
        '<table><tr>'
        '<td><img src="https://x.test/a.png" alt="shot"></td>'
        '<td><figure><img src="https://x.test/b.png"></figure></td>'
        "</tr></table>"
    )

    result = MarkdownConverter().convert(html)

    assert "![shot](https://x.test/a.png)" in result
    assert "![](https://x.test/b.png)" in result


def test_body_h1_demoted_to_h2():
    html = "<h1>Method One</h1><p>text</p><h1>Method Two</h1>"

    result = MarkdownConverter().convert(html)

    assert "## Method One" in result
    assert "## Method Two" in result
    assert not any(line.startswith("# ") for line in result.splitlines())


def test_angle_bracket_placeholder_escaped():
    html = "<p>Grant admin consent for &lt;your organization&gt;</p>"

    result = MarkdownConverter().convert(html)

    assert "\\<your organization\\>" in result
    assert "<your organization>" not in result


def test_placeholder_in_inline_code_not_escaped():
    html = "<p>Run <code>&lt;your key&gt;</code> here</p>"

    result = MarkdownConverter().convert(html)

    assert "`<your key>`" in result
    assert "\\<your key\\>" not in result


def test_comparison_operator_not_escaped():
    html = "<p>count &lt; 5 and total &gt; 0</p>"

    result = MarkdownConverter().convert(html)

    assert "count < 5 and total > 0" in result
    assert "\\<" not in result


def test_anchor_skips_unanchored_same_text_heading():
    # occurrence ordinal counts ALL same-text headings, not just anchored ones
    html = """
    <h2>Steps</h2><p>first section</p>
    <a name="SecondSteps"></a><h2>Steps</h2><p>second section</p>
    """

    result = MarkdownConverter().convert(html)
    step_lines = [
        line for line in result.splitlines() if line.startswith("## Steps")
    ]

    assert len(step_lines) == 2
    assert '<a id="SecondSteps">' not in step_lines[0]
    assert '<a id="SecondSteps"></a>' in step_lines[1]


def test_anchor_heading_with_escaped_underscore():
    # markdownify escapes _ in the heading; matching must undo the escape
    html = '<a name="ResetKey"></a><h2>Reset your API_key</h2>'

    result = MarkdownConverter().convert(html)

    assert (
        '## Reset your API\\_key <a id="ResetKey"></a>' in result
        or '## Reset your API_key <a id="ResetKey"></a>' in result
    )


def test_anchor_not_injected_into_code_fence():
    html = """
    <pre><code>## Install
run this</code></pre>
    <a name="FenceTarget"></a><h2>Install</h2>
    """

    result = MarkdownConverter().convert(html)
    segments = result.split("```")

    # segments[1] is the first fenced block content — must stay clean
    assert '<a id="FenceTarget">' not in segments[1]
    assert '## Install <a id="FenceTarget"></a>' in result


def test_non_adjacent_anchor_does_not_attach_to_unrelated_heading():
    html = """
    <p><a name="ParaTarget"></a>Some target text.</p>
    <p>more content</p>
    <h2>Unrelated next section</h2>
    """

    result = MarkdownConverter().convert(html)

    assert "Unrelated next section <a id" not in result
    # standalone anchor line lands before the labelled paragraph
    anchor_pos = result.find('<a id="ParaTarget"></a>')
    text_pos = result.find("Some target text.")
    assert anchor_pos != -1
    assert anchor_pos < text_pos


def test_video_becomes_labeled_link():
    html = '<video title="My Video" src="https://x.test/v.mp4" controls></video>'

    result = MarkdownConverter().convert(html)

    assert "[My Video](https://x.test/v.mp4)" in result
    assert "[](" not in result


def test_table_without_thead_no_blank_header():
    html = (
        "<table><tbody>"
        "<tr><td><strong>NOTE</strong></td></tr>"
        "<tr><td>body text</td></tr>"
        "</tbody></table>"
    )

    result = MarkdownConverter().convert(html)

    assert "|  |" not in result
    assert "| **NOTE** |" in result
    assert "| --- |" in result
    assert "| body text |" in result


def test_table_with_thead_unchanged():
    html = (
        "<table><thead><tr><th>English</th><th>Japanese</th></tr></thead>"
        "<tbody><tr><td>a</td><td>b</td></tr></tbody></table>"
    )

    result = MarkdownConverter().convert(html)

    assert "| English | Japanese |" in result
    assert "| --- | --- |" in result
    assert "| a | b |" in result


def test_table_cell_br_preserved():
    html = (
        "<table><tr><td>line one<br><br>line two</td></tr></table>"
    )

    result = MarkdownConverter().convert(html)

    assert result.count("<br>") == 2


def test_paragraph_hard_break_preserved():
    html = "<p>line1<br>line2</p>"

    result = MarkdownConverter().convert(html)

    assert "line1  \nline2" in result


def test_anchor_img_between_not_glued():
    html = (
        '<p><a name="im1"></a></p>'
        '<img src="https://x.test/pic.png" alt="pic">'
        "<h2>Head G</h2>"
    )

    result = MarkdownConverter().convert(html)

    assert "Head G <a id" not in result
    anchor_pos = result.find('<a id="im1"></a>')
    assert anchor_pos != -1
    assert anchor_pos < result.find("![pic](https://x.test/pic.png)")


def test_anchor_wrapper_content_not_glued():
    html = (
        '<div><a name="x22"></a>'
        "<p>Important intro paragraph that is not empty</p></div>"
        "<h2>Later Heading</h2>"
    )

    result = MarkdownConverter().convert(html)

    assert "Later Heading <a id" not in result
    anchor_pos = result.find('<a id="x22"></a>')
    assert anchor_pos != -1
    assert anchor_pos < result.find("Important intro paragraph")


def test_anchor_nested_section_pairs():
    html = (
        "<section>"
        '<p><a name="NestedFrag"></a></p>'
        "<h2>Install</h2><p>body</p>"
        "</section>"
    )

    result = MarkdownConverter().convert(html)

    assert '## Install <a id="NestedFrag"></a>' in result


def test_blockquote_and_list_headings_pair_correctly():
    html = (
        '<blockquote><h2>Usage<a name="FirstUsage"></a></h2></blockquote>'
        '<h2>Usage<a name="SecondUsage"></a></h2>'
    )

    result = MarkdownConverter().convert(html)
    lines = result.splitlines()
    bq = next(line for line in lines if line.startswith("> ## Usage"))
    plain = next(line for line in lines if line.startswith("## Usage"))

    assert '<a id="FirstUsage"></a>' in bq
    assert '<a id="SecondUsage"></a>' in plain
    assert "SecondUsage" not in bq
    assert "FirstUsage" not in plain


def test_fence_info_string_does_not_desync():
    # ```py inside fence content is NOT a closing fence (CommonMark)
    html = (
        "<pre>keep\n```py\n# Setup\ny</pre>"
        '<a name="S1"></a><h2>Setup</h2>'
        '<a name="S2"></a><h2>Setup</h2>'
    )

    result = MarkdownConverter().convert(html)

    first = result.find("```")
    last = result.rfind("```")
    assert "<a id=" not in result[first:last]

    setup_lines = [
        line for line in result.splitlines() if line.startswith("## Setup")
    ]
    assert len(setup_lines) == 2
    assert '<a id="S1"></a>' in setup_lines[0]
    assert '<a id="S2"></a>' in setup_lines[1]


def test_block_needle_prefers_exact_match():
    # short needle "Warning" must not claim the earlier heading
    # "Warning: read first" via substring
    html = (
        "<h2>Warning: read first</h2><p>body text</p>"
        '<div><a name="w1"></a><p>Warning</p></div>'
    )

    result = MarkdownConverter().convert(html)

    assert "Warning: read first <a" not in result
    anchor_pos = result.find('<a id="w1"></a>')
    assert anchor_pos != -1
    assert anchor_pos > result.find("## Warning: read first")
    assert anchor_pos < result.find("\nWarning\n")


def test_block_needle_multi_paragraph_wrapper():
    # needle must come from the FIRST paragraph, not joined text
    html = (
        '<div><a name="m31"></a>'
        "<p>Line one of wrapper</p><p>line two of wrapper</p></div>"
    )

    result = MarkdownConverter().convert(html)

    anchor_pos = result.find('<a id="m31"></a>')
    assert anchor_pos != -1
    assert anchor_pos < result.find("Line one of wrapper")


def test_block_needle_with_underscore_text():
    # md escapes _ as \_; needle must be normalized the same way
    html = (
        '<p><a name="Underscore"></a>Reset the API_key now.</p>'
        "<p>more content</p>"
    )

    result = MarkdownConverter().convert(html)

    assert '<a id="Underscore"></a>' in result


def test_duplicate_frag_falls_through_to_later_occurrence():
    # first (body-level) occurrence is placeable as a block label;
    # the frag must be claimed exactly once, never lost
    html = (
        '<a name="Dup"></a><p>unrelated nontrivial content</p>'
        '<h2>Topic<a href="#Dup"></a></h2>'
    )

    result = MarkdownConverter().convert(html)

    assert result.count('<a id="Dup"></a>') == 1


def test_quote_in_frag_attribute_escaped():
    html = '<a name="a&quot;b"></a><h2>Quoted</h2>'

    result = MarkdownConverter().convert(html)

    assert '<a id="a&quot;b"></a>' in result
    assert '<a id="a"b">' not in result


def test_heading_count_mismatch_drops_targets():
    # <h2> inside <td> produces no ATX line in markdown -> counts differ
    # -> every heading target must dangle rather than misalign
    html = (
        "<table><tr><td><h2>Inner Head</h2></td></tr></table>"
        '<a name="Real"></a><h2>Real Heading</h2>'
    )

    result = MarkdownConverter().convert(html)

    assert "<a id=" not in result


def test_blockquote_fence_not_counted_as_heading():
    html = (
        "<blockquote><pre><code>## Install</code></pre></blockquote>"
        '<a name="F"></a><h2>Install</h2>'
    )

    result = MarkdownConverter().convert(html)

    assert '## Install <a id="F"></a>' in result
    assert '> ## Install <a id' not in result


def test_list_fence_opener_recognized():
    html = (
        "<ul><li><pre><code>x</code></pre></li></ul>"
        '<a name="F"></a><h2>Alpha</h2>'
    )

    result = MarkdownConverter().convert(html)

    assert '## Alpha <a id="F"></a>' in result


def test_normalize_preserves_blockquote_fence_content():
    html = (
        "<blockquote><pre><code>trail   \n&lt;div&gt;keep</code>"
        "</pre></blockquote>"
    )

    result = MarkdownConverter().convert(html)

    # fence content byte-sacred: trailing spaces and raw tags survive
    assert "> trail   \n" in result
    assert "> <div>keep" in result
    assert "\\<div\\>" not in result


def test_prose_atx_level_mismatch_dangles():
    # prose '# S' counts as a heading (CommonMark) and balances the
    # td-dropped real heading; level guard (h2 vs h1) must refuse it
    html = (
        "<table><tr><td><h2>S</h2></td></tr></table>"
        '<a name="X"></a><h2>S</h2><p># S</p>'
    )

    result = MarkdownConverter().convert(html)

    assert "<a id=" not in result


def test_duplicate_frag_falls_through_when_heading_dangles():
    # first F is a heading candidate that fails the count guard; the
    # duplicate must still land as a block target before "text"
    html = (
        "<table><tr><td><h2>T</h2></td></tr></table>"
        '<a name="F"></a><h2>H</h2>'
        '<a name="F"></a><p>text</p>'
    )

    result = MarkdownConverter().convert(html)

    anchor_pos = result.find('<a id="F"></a>')
    assert anchor_pos != -1
    assert anchor_pos < result.find("text")


def test_video_before_anchor_uses_src_needle():
    # collect runs BEFORE preserve, so each anchor's needle is its own
    # src URL — default title "Video" must not collide
    html = (
        '<a name="V1"></a><video src="https://x.test/1.mp4"></video>'
        "<p>intro</p>"
        '<a name="V2"></a><video src="https://x.test/2.mp4"></video>'
    )

    result = MarkdownConverter().convert(html)

    v1 = result.find('<a id="V1"></a>')
    v2 = result.find('<a id="V2"></a>')
    assert v1 != -1 and v2 != -1
    url1 = result.find("](https://x.test/1.mp4)")
    url2 = result.find("](https://x.test/2.mp4)")
    assert v1 < url1 < v2 < url2


def test_src_needle_skips_earlier_mention():
    # an earlier paragraph mentioning the same URL must not claim the
    # anchor — only the line whose destination IS the URL counts
    html = (
        "<p>See http://ex.com/a.png here</p>"
        '<a name="F"></a><img src="http://ex.com/a.png">'
    )

    result = MarkdownConverter().convert(html)

    anchor_pos = result.find('<a id="F"></a>')
    assert anchor_pos != -1
    assert anchor_pos > result.find("See http://ex.com/a.png here")
    assert anchor_pos < result.find("![")


def test_wrapper_anchor_containing_heading():
    html = '<a name="W1"><h2>Wrapped</h2></a><p>after</p>'

    result = MarkdownConverter().convert(html)

    assert '## Wrapped <a id="W1"></a>' in result


def test_empty_heading_counted():
    html = '<h2></h2><a name="F"></a><h2>H</h2>'

    result = MarkdownConverter().convert(html)

    assert '## H <a id="F"></a>' in result


def test_video_title_with_bracket_escaped():
    html = '<video src="https://x.test/v.mp4" title="a]b"></video>'

    result = MarkdownConverter().convert(html)

    assert "[a\\]b](https://x.test/v.mp4)" in result


def test_normalize_keeps_code_blank_lines():
    html = '<pre><code class="language-python">def f():\n\n    return 1</code></pre>'

    result = MarkdownConverter().convert(html)

    assert "def f():\n\n    return 1" in result
