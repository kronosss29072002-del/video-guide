import re
from collections import defaultdict
from html import escape as html_escape
from html import unescape

from bs4 import BeautifulSoup, NavigableString, Tag
from markdownify import markdownify


class MarkdownConverter:
    """Converts Zendesk article HTML into clean Markdown.

    Responsibility: normalize HTML content only — no file I/O,
    no knowledge of article metadata (id/title/url).
    """

    REMOVE_SELECTORS = [
        "script",
        "style",
        "noscript",
        # website chrome only — NOT form/button: a form may hold setup
        # instructions and a button may label a step the reader needs
        "nav",
        "header",
        "footer",
        '[role="navigation"]',
        ".article-votes",
        ".article-footer",
        ".related-articles",
        ".cookie-banner",
        ".advertisement",
        ".breadcrumbs",
        ".share",
    ]

    HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
    _NON_CONTENT_NODES = (
        "Comment",
        "CData",
        "Declaration",
        "ProcessingInstruction",
        "Doctype",
    )
    _CONTENT_MEDIA = (
        "img", "iframe", "video", "audio", "br", "hr", "input",
        "table", "ul", "ol", "pre", "button", "form", "svg", "canvas",
    )
    # survives markdownify untouched; restored to raw <br> after _normalize
    # (markdownify's table cells strip newlines, destroying <br> breaks)
    _BLOCK_BREAK_SENTINEL = "\u27e6BR\u27e7"

    def convert(self, html: str) -> str:
        if not html or not html.strip():
            return ""

        soup = BeautifulSoup(html, "html.parser")
        self._remove_unwanted_elements(soup)
        self._remove_related_articles(soup)
        self._demote_body_h1(soup)
        # Collect BEFORE _preserve_embedded_content: preserve rewrites
        # video/audio/iframe into <a> tags, which would make media-src
        # needles unreachable and collide on default link text.
        heading_targets, heading_plains, heading_levels, block_targets = (
            self._collect_anchor_targets(soup)
        )
        self._preserve_embedded_content(soup)
        self._prepare_table_breaks(soup)

        markdown = markdownify(
            str(soup),
            heading_style="ATX",
            code_language_callback=self._detect_code_language,
            # markdownify strips <img> to bare alt text inside tables
            # unless the parent tag is listed here.
            keep_inline_images_in=["td", "th", "figure"],
            # without this, thead-less tables get a fabricated empty
            # header row (|  |) above their first real row.
            table_infer_header=True,
        )
        markdown = self._normalize(markdown)
        markdown = markdown.replace(self._BLOCK_BREAK_SENTINEL, "<br>")
        return self._inject_anchors(
            markdown, heading_targets, heading_plains, heading_levels,
            block_targets,
        )

    def _remove_unwanted_elements(self, soup: BeautifulSoup) -> None:
        for selector in self.REMOVE_SELECTORS:
            for element in soup.select(selector):
                element.decompose()

    def _remove_related_articles(self, soup: BeautifulSoup) -> None:
        """Zendesk marks this block with <a name="RelatedArticles"> + <h2>,
        not with a CSS class, so REMOVE_SELECTORS alone cannot catch it."""
        to_remove: list[Tag] = []
        seen_ids: set[int] = set()

        def mark(el: Tag | None) -> None:
            if el is not None and id(el) not in seen_ids:
                seen_ids.add(id(el))
                to_remove.append(el)

        # <h2>Related Articles</h2> followed by a link list
        for heading in soup.find_all(["h2", "h3"]):
            if heading.get_text(strip=True).lower() != "related articles":
                continue
            mark(heading)
            for sibling in heading.next_siblings:
                if not isinstance(sibling, Tag):
                    continue  # whitespace between tags
                if sibling.name in ("ul", "ol"):
                    mark(sibling)
                else:
                    break
            # the <hr> + empty <p><a name=...></a></p> that precede the heading
            for sibling in heading.previous_siblings:
                if not isinstance(sibling, Tag):
                    continue
                if sibling.name == "hr" or (
                    sibling.name == "p" and not sibling.get_text(strip=True)
                ):
                    mark(sibling)
                else:
                    break

        # bare anchor markers, in case the heading wording differs
        for anchor in soup.find_all("a", attrs={"name": True}):
            if "related" not in (anchor.get("name") or "").lower():
                continue
            wrapper = anchor.parent
            if (
                wrapper is not None
                and wrapper.name == "p"
                and not wrapper.get_text(strip=True)
            ):
                mark(wrapper)
            else:
                mark(anchor)

        for el in to_remove:
            el.decompose()

    @staticmethod
    def _demote_body_h1(soup: BeautifulSoup) -> None:
        """The writer prepends the article title as the only H1, so any
        body-level <h1> (authors misuse it for mid-document sections)
        would create competing document titles — demote to h2."""
        for h1 in soup.find_all("h1"):
            h1.name = "h2"

    def _preserve_embedded_content(self, soup: BeautifulSoup) -> None:
        """Keep iframes/videos/audios discoverable as labeled links
        instead of dropping them or emitting an empty [](src) link."""
        defaults = {
            "iframe": "Embedded content",
            "video": "Video",
            "audio": "Audio",
        }
        for tag in soup.find_all(["iframe", "video", "audio"]):
            src = tag.get("src") or ""
            if not src:
                source = tag.find("source")
                if source is not None:
                    src = source.get("src") or ""
            title = tag.get("title") or defaults.get(
                tag.name, "Embedded content"
            )
            # markdownify emits [title](src) without escaping brackets;
            # an unbalanced ] would break the generated link
            safe_title = (
                title.replace("\\", "\\\\")
                .replace("[", "\\[")
                .replace("]", "\\]")
            )
            if src:
                replacement = soup.new_tag("a", href=src)
                replacement.string = safe_title
                tag.replace_with(replacement)
            else:
                tag.decompose()

    @classmethod
    def _prepare_table_breaks(cls, soup: BeautifulSoup) -> None:
        """markdownify's convert_td collapses newlines to spaces, which
        destroys <br> paragraph breaks inside table cells. Swap each <br>
        for a sentinel that survives conversion; restored after."""
        for cell in soup.find_all(["td", "th"]):
            for br in cell.find_all("br"):
                br.replace_with(NavigableString(cls._BLOCK_BREAK_SENTINEL))

    def _collect_anchor_targets(
        self, soup: BeautifulSoup
    ) -> tuple[dict[int, list[str]], list[str], list[int], list[tuple[str, str]]]:
        """Find empty anchors that markdownify would drop.

        Returns:
        - heading_targets: heading index (document order among ALL
          headings) -> [frags]. Position-based pairing means duplicate
          heading texts can never misalign. Duplicate frags across
          occurrences are ALL collected — final claim-on-place happens
          in _inject_anchors, where placement can actually fail (count/
          text/level mismatch) without burning a later duplicate.
        - heading_plains: normalized text per heading, verified against
          the markdown side before any anchor is attached.
        - heading_levels: h1..h6 as int (post-demote), a third pairing
          guard — prose paragraphs starting with '# ' can otherwise
          balance a dropped heading and cause a silent misattach.
        - block_targets: (needle, frag) for anchors labelling
          non-heading content; injected as a standalone line before the
          matched block.

        Covers <a name="F"> markers before headings (Zendesk TOC
        pattern), empty <a href="#F"> self-links inside headings, and
        anchors that WRAP a heading (<a name><h2>...</h2></a>).
        """
        headings = soup.find_all(self.HEADING_TAGS)
        heading_index = {id(h): i for i, h in enumerate(headings)}
        heading_plains = [self._plain_inline(h.get_text()) for h in headings]
        heading_levels = [int(h.name[1]) for h in headings]

        heading_targets: dict[int, list[str]] = defaultdict(list)
        block_targets: list[tuple[str, str]] = []

        for anchor in soup.find_all("a"):
            frag: str | None = None
            name = anchor.get("name")
            href = anchor.get("href") or ""
            if name:
                frag = unescape(str(name))
            elif href.startswith("#") and len(href) > 1:
                frag = unescape(href[1:])
            if not frag:
                continue

            # an anchor that WRAPS a heading labels it — its text is the
            # heading's own text, not a "real link"
            contained = anchor.find(self.HEADING_TAGS)
            if anchor.get_text(strip=True) and contained is None:
                continue  # real links survive as markdown links

            in_heading = anchor.find_parent(self.HEADING_TAGS) or contained
            if in_heading is not None:
                idx = heading_index.get(id(in_heading))
                if idx is not None:
                    heading_targets[idx].append(frag)
                continue

            heading = anchor.find_next(self.HEADING_TAGS)
            if heading is not None and self._trivially_precedes_heading(
                anchor, heading
            ):
                idx = heading_index.get(id(heading))
                if idx is not None:
                    heading_targets[idx].append(frag)
                    continue

            needle = self._first_content_needle(anchor)
            if needle:
                block_targets.append((needle, frag))
            # else: nothing local to label — a duplicate elsewhere may

        return dict(heading_targets), heading_plains, heading_levels, block_targets

    @classmethod
    def _trivially_precedes_heading(cls, anchor: Tag, heading: Tag) -> bool:
        """True when only whitespace/empty wrappers sit between the
        anchor and the heading (the Zendesk <p><a name></a></p> + <h2>
        pattern). Walks forward from the anchor itself via next_elements
        so content nested inside wrappers, bare <img>/<br> siblings, and
        headings nested in sections are all handled correctly."""
        for el in anchor.next_elements:
            if el is heading:
                return True
            if isinstance(el, NavigableString):
                if el.__class__.__name__ in cls._NON_CONTENT_NODES:
                    continue
                if el.strip():
                    return False
                continue
            if isinstance(el, Tag):
                if heading in el.descendants:
                    # wrapper on the path to the heading; its children
                    # are walked next and checked individually
                    continue
                if el.name in cls._CONTENT_MEDIA:
                    return False
                if el.get_text(strip=True):
                    return False
                # empty structural wrappers (p/div/span/a...) keep going
        return False

    @classmethod
    def _first_content_needle(cls, anchor: Tag) -> str:
        """Normalized text of the first content after the anchor — the
        block the anchor labels. Media tags fall back to their src (the
        markdown line always contains it); br/hr have no label point."""
        for el in anchor.next_elements:
            if isinstance(el, NavigableString):
                if el.__class__.__name__ in cls._NON_CONTENT_NODES:
                    continue
                if el.strip():
                    return cls._plain_inline(el.strip())
                continue
            if isinstance(el, Tag):
                if el.name in ("img", "iframe", "video", "audio"):
                    return el.get("src") or ""
                if el.name in ("br", "hr"):
                    return ""
        return ""

    @classmethod
    def _inject_anchors(
        cls,
        markdown: str,
        heading_targets: dict[int, list[str]],
        heading_plains: list[str],
        heading_levels: list[int],
        block_targets: list[tuple[str, str]],
    ) -> str:
        """Attach explicit <a id> anchors so original fragment links keep
        resolving without depending on any renderer's auto-slug algorithm.

        Heading pairing is POSITION-based (HTML heading index -> markdown
        heading index) with three fail-safe guards:
        - heading counts must match exactly (a dropped/extra markdown
          heading means alignment is unknown -> all targets dangle);
        - each pair's normalized text must match;
        - each pair's level must match (h2 vs a prose '# ...' line).
        Mismatch -> that target dangles, never misattaches.

        Claim-on-place lives HERE (not at collection): a heading target
        that fails a guard leaves its frags unclaimed so a duplicate
        block-target occurrence can still land.

        The markdown scan is fence-aware under CommonMark rules with
        blockquote/list prefixes (``` nested in > or * containers),
        and strips those prefixes from heading lines ('> ## h').
        """
        if not heading_targets and not block_targets:
            return markdown

        lines = markdown.split("\n")

        # single pass: fence state, heading detection, plain text
        md_headings: list[tuple[int, str, int]] = []
        line_plain: list[str | None] = [None] * len(lines)
        in_fence = False
        fence_len = 0
        for i, line in enumerate(lines):
            fence_m = cls._fence_match(line)
            if in_fence:
                if (
                    fence_m
                    and not fence_m.group(2).strip()
                    and len(fence_m.group(1)) >= fence_len
                ):
                    in_fence = False
                continue
            if fence_m:
                in_fence = True
                fence_len = len(fence_m.group(1))
                continue
            # empty ATX heading ('##') is valid CommonMark; '#tag' is not
            heading_m = re.match(
                r"^(?:>\s+)*(?:(?:[*+-]|\d+[.)])\s+)?(#{1,6})(?:\s+(.*?))?\s*$",
                line,
            )
            if heading_m:
                md_headings.append(
                    (
                        i,
                        cls._plain_inline(heading_m.group(2) or ""),
                        len(heading_m.group(1)),
                    )
                )
            else:
                line_plain[i] = cls._plain_inline(line)

        placed_frags: set[str] = set()
        attach: dict[int, list[str]] = {}
        if heading_targets and len(md_headings) == len(heading_plains):
            for h_idx, frags in heading_targets.items():
                if h_idx >= len(md_headings):
                    continue
                line_idx, plain, level = md_headings[h_idx]
                if (
                    plain != heading_plains[h_idx]
                    or level != heading_levels[h_idx]
                ):
                    continue  # mismatch -> dangle, never glue
                for frag in frags:
                    if frag in placed_frags:
                        continue
                    placed_frags.add(frag)
                    attach.setdefault(line_idx, []).append(frag)
        # count mismatch -> heading targets stay unplaced (fail-safe);
        # duplicates may still land via block_targets below

        insert_before: dict[int, list[str]] = {}
        remaining: list[tuple[str, str]] = []
        for needle, frag in block_targets:
            if frag in placed_frags:
                continue
            hit = next(
                (
                    i
                    for i, p in enumerate(line_plain)
                    if p is not None and p == needle
                ),
                None,
            )
            if hit is not None:
                placed_frags.add(frag)
                insert_before.setdefault(hit, []).append(frag)
            else:
                remaining.append((needle, frag))
        # pass B: substring best-effort for what exact match missed.
        # URL needles only match a line whose link/image destination IS
        # that URL — an earlier paragraph merely mentioning it must not
        # claim the anchor; text needles check plain and raw line
        # (_plain_inline unwraps ![alt](url), erasing the URL).
        for needle, frag in remaining:
            if frag in placed_frags:
                continue
            if "://" in needle:
                hit = next(
                    (
                        i
                        for i, line in enumerate(lines)
                        if line_plain[i] is not None
                        and "](" + needle in line
                    ),
                    None,
                )
            else:
                hit = next(
                    (
                        i
                        for i, line in enumerate(lines)
                        if line_plain[i] is not None
                        and (needle in line_plain[i] or needle in line)
                    ),
                    None,
                )
            if hit is not None:
                placed_frags.add(frag)
                insert_before.setdefault(hit, []).append(frag)

        if not attach and not insert_before:
            return markdown

        out: list[str] = []
        for i, line in enumerate(lines):
            if i in insert_before:
                for frag in insert_before[i]:
                    out.append("")
                    out.append(f'<a id="{html_escape(frag, quote=True)}"></a>')
                    out.append("")
            if i in attach:
                line += "".join(
                    f' <a id="{html_escape(frag, quote=True)}"></a>'
                    for frag in attach[i]
                )
            out.append(line)
        return "\n".join(out)

    @staticmethod
    def _fence_match(line: str) -> "re.Match[str] | None":
        """Match a CommonMark fence line, tolerating the blockquote/list
        prefixes markdownify emits for nested content (`> ``` ` etc.).
        Groups: (1) backtick run, (2) info string / rest of line."""
        return re.match(
            r"^(?:>\s+)*(?:(?:[*+-]|\d+[.)])\s+)?\s*(`{3,})(.*)$",
            line,
        )

    @staticmethod
    def _plain_inline(text: str) -> str:
        """Normalize heading/line text for matching across the HTML→MD
        transformation: undo backslash escapes (markdownify escapes _ * `
        and _normalize escapes tag-like text), unwrap markdown links,
        strip emphasis markers, collapse whitespace."""
        text = re.sub(r"\\(.)", r"\1", text)
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"[`*_]", "", text)
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _detect_code_language(pre_tag: Tag) -> str:
        """Derive ```language from class="language-x" / "lang-x"."""
        candidates: list[str] = []
        code = pre_tag.find("code") if pre_tag else None
        if code:
            candidates.extend(code.get("class") or [])
        if pre_tag:
            candidates.extend(pre_tag.get("class") or [])
        for class_name in candidates:
            if class_name.startswith(("language-", "lang-")):
                return class_name.split("-", 1)[1]
        return ""

    @classmethod
    def _normalize(cls, markdown: str) -> str:
        """Line-based cleanup with CommonMark-aware fence tracking.

        - fenced code lines are byte-sacred (an embedded ``` line with an
          info string does NOT close the fence, so content is never
          mistaken for prose);
        - trailing whitespace: 2+ spaces become a hard break (kept as
          exactly two), single stray spaces are stripped;
        - consecutive blank lines collapse to one;
        - tag-like <placeholder> text is backslash-escaped so CommonMark
          cannot swallow it (markdownify never emits raw HTML itself).
        """
        if not markdown.strip():
            return ""

        out: list[str] = []
        in_fence = False
        fence_len = 0
        for line in markdown.split("\n"):
            fence_m = cls._fence_match(line)
            if in_fence:
                out.append(line)
                if (
                    fence_m
                    and not fence_m.group(2).strip()
                    and len(fence_m.group(1)) >= fence_len
                ):
                    in_fence = False
                continue
            if fence_m:
                in_fence = True
                fence_len = len(fence_m.group(1))
                out.append(line)
                continue

            if not line.strip():
                if out and out[-1] == "":
                    continue  # at most one consecutive blank line
                out.append("")
                continue

            # hard break (CommonMark: 2+ trailing spaces) vs stray space
            if re.search(r"[ \t]{2,}$", line):
                line = re.sub(r"[ \t]+$", "  ", line)
            else:
                line = re.sub(r"[ \t]+$", "", line)

            # escape tag-like text outside inline code spans
            pieces = re.split(r"(`[^`\n]+`)", line)
            for j, piece in enumerate(pieces):
                if j % 2 == 0:
                    pieces[j] = re.sub(
                        r"<([A-Za-z][A-Za-z0-9]*(?:\s+[A-Za-z0-9-]+)*)\s*>",
                        r"\\<\1\\>",
                        piece,
                    )
            out.append("".join(pieces))

        return "\n".join(out).strip() + "\n"
