"""Untrusted job-description HTML -> restricted node tree (P1-T16 acceptance 3, FR-SRC-7).

Output shape (matches `SafeBlock`/`SafeInline` in src/lib/safeContent.ts, which re-validates):
  block:  {"type": "paragraph", "children": [inline]}
          {"type": "heading", "level": 3|4, "children": [inline]}
          {"type": "list", "ordered": bool, "items": [{"children": [inline]}]}
  inline: {"type": "text", "text": str}
          {"type": "strong"|"emphasis", "children": [inline]}
          {"type": "link", "href": str, "rel": LINK_REL, "children": [inline]}
          {"type": "line_break"}

Rules:
- Allowlist only. p/div/section/... become paragraph boundaries; h1-h3 -> level 3, h4-h6 ->
  level 4 (a description never competes with the page's own h1/h2); b/strong -> strong,
  i/em -> emphasis; ul/ol/li -> list (nested lists are flattened into items).
- script, style, iframe, object, embed, svg, math, template, noscript, form controls, head:
  dropped WITH their content. Every other tag is unwrapped (its text is kept).
- No attribute survives except a link's href, which must be an absolute http(s) URL without
  credentials, control or bidi characters, with tracking (utm_*) parameters removed. Unsafe
  links keep their words and lose the link. Nested links are flattened. Every link carries
  `rel` = LINK_REL (the SPA also forces it). Links are NEVER fetched server-side.
- Emails and phone numbers are replaced in all text (U-10 default); a link whose URL carries
  an email or phone number is dropped to text.
- Bidi overrides/isolates and zero-width characters are removed; whitespace collapses.
- Caps: input characters, element depth, node count and total text. Exceeding a cap sets
  `truncated`.
- The raw HTML is never kept: only its SHA-256 (`raw_sha256`) for change detection.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

Node = dict[str, Any]

LINK_REL = "nofollow noopener noreferrer"  # == UNTRUSTED_LINK_REL in src/lib/safeContent.ts
MAX_INPUT_CHARS = 1_000_000
MAX_TEXT_CHARS = 50_000  # whole tree and plain text (frontend allows 200k; we store less)
MAX_TEXT_NODE_CHARS = 20_000  # frontend SAFE_LIMITS.maxTextLength
MAX_NODES = 5_000  # frontend SAFE_LIMITS.maxNodes
MAX_DEPTH = 32  # DOM depth kept while parsing; deeper tags are unwrapped
# strong/emphasis/link nesting kept in the tree; deeper wrappers are unwrapped. Blocks start
# inlines at depth 1 (list items at 2) in normalizeSafeTree, so 6 stays within its maxDepth 8.
MAX_INLINE_DEPTH = 6
MAX_HREF_CHARS = 2_048

_DROP_WITH_CONTENT = frozenset(
    {
        "script", "style", "iframe", "frame", "frameset", "object", "embed", "applet",
        "svg", "math", "template", "noscript", "noembed", "noframes", "head", "title",
        "textarea", "select", "option", "button", "canvas", "audio", "video", "xmp",
        "plaintext",
    }
)  # fmt: skip
_VOID = frozenset(
    {"br", "img", "hr", "input", "meta", "link", "wbr", "source", "area", "base", "col",
     "param", "track", "keygen", "embed"}
)  # fmt: skip
_BLOCK_CONTAINERS = frozenset(
    {"p", "div", "section", "article", "aside", "header", "footer", "main", "nav",
     "blockquote", "pre", "figure", "figcaption", "address", "details", "summary", "dl",
     "dt", "dd", "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "hr",
     "center", "form", "fieldset", "body", "html"}
)  # fmt: skip
_HEADINGS = {"h1": 3, "h2": 3, "h3": 3, "h4": 4, "h5": 4, "h6": 4}
_STRONG = frozenset({"strong", "b"})
_EMPHASIS = frozenset({"em", "i"})

_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_WS = re.compile(r"\s+")
_HREF_FORBIDDEN = re.compile(r"[\x00-\x20\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff\\]")

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_URL_EMAIL = re.compile(r"[^/?#&=\s]+(?:@|%40)[A-Za-z0-9\-]+\.[A-Za-z]{2,}", re.IGNORECASE)
# Messaging deep links that carry a phone number (WhatsApp, Telegram by number).
_MESSAGING = re.compile(
    r"(?:https?://)?(?:www\.)?(?:wa\.me/\+?\d{6,15}"
    r"|api\.whatsapp\.com/send/?\?(?:[^\s#]*&)?phone=(?:\+|%2B)?\d{6,15}"
    r"|t\.me/(?:\+|%2B)\d{6,15})[^\s<>\"']*",
    re.IGNORECASE,
)
# Calling codes accepted WITHOUT a leading "+" (Kenya and neighbours first, then common ones).
# "1" (NANP) is left to the North American pattern to avoid matching salaries such as 100000.
_BARE_CALLING_CODES = (
    "254|255|256|250|251|252|257|211|233|234|237|27|20|212|971|966|974|"
    "44|353|49|33|34|39|31|32|41|43|46|47|45|48|351|91|92|880|94|63|62|60|65|66|84|86|81|82|"
    "61|64|55|52|54|56|57|51|90|972"
)
_PHONES = (
    # International: optional "(", +CC, optional ")", then 2-6 groups of digits.
    re.compile(r"(?<![\w+(])\(?\+\d{1,3}\)?(?:[ .\-]?\(?\d{1,4}\)?){2,6}(?!\w)"),
    # North American: (555) 123-4567, 555-123-4567, 555.123.4567.
    re.compile(r"(?<![\w(])(?:\(\d{3}\)\s?|\d{3}[ .\-])\d{3}[ .\-]\d{4}(?!\w)"),
    # National trunk-prefixed: 0712 345 678, 020 7946 0958, 07123 456789, 0712345678.
    re.compile(r"(?<![\w.,$])0\d{2,4}(?:[ .\-]?\d{2,6}){1,4}(?![\w.,])"),
    # Bare calling code: 254 712 345 678, 254712345678.
    re.compile(
        rf"(?<![\w.,$+\-])(?:{_BARE_CALLING_CODES})"
        r"(?:\d{7,12}|(?:[ .\-]\d{2,4}){2,5})(?![\w.,])"
    ),
)
EMAIL_PLACEHOLDER = "[email removed]"
PHONE_PLACEHOLDER = "[phone removed]"


def _digits(text: str) -> int:
    return sum(ch.isdigit() for ch in text)


def strip_contacts(text: str) -> str:
    """Replace emails, phone numbers (9-15 digits) and messaging links with placeholders.

    NFKC-normalizes first so fullwidth digits and "@" variants are caught.
    """
    text = unicodedata.normalize("NFKC", text)
    text = _MESSAGING.sub(PHONE_PLACEHOLDER, text)
    text = _EMAIL.sub(EMAIL_PLACEHOLDER, text)
    for pattern in _PHONES:
        text = pattern.sub(
            lambda m: PHONE_PLACEHOLDER if 9 <= _digits(m.group(0)) <= 15 else m.group(0), text
        )
    return text


def _contains_contact(text: str) -> bool:
    text = unicodedata.normalize("NFKC", text)
    return bool(_URL_EMAIL.search(text)) or strip_contacts(text) != text


def safe_href(raw: str) -> str | None:
    """Absolute http(s) URL without credentials; tracking params removed; else None."""
    if not raw or len(raw) > MAX_HREF_CHARS or _HREF_FORBIDDEN.search(raw):
        return None
    try:
        parts = urlsplit(raw)
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    if "@" in parts.netloc or not raw.lower().startswith(("http://", "https://")):
        return None
    query = urlencode(
        [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
         if not k.lower().startswith("utm_")]
    )  # fmt: skip
    href = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, query, ""))
    if _contains_contact(raw) or _contains_contact(href):
        return None
    return href


# --- phase 1: tolerant DOM ----------------------------------------------------------------


@dataclass
class _Element:
    tag: str
    href: str | None = None
    children: list[_Element | str] = field(default_factory=list)


class _DomBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Element("root")
        self.stack: list[_Element] = [self.root]
        self.skip: list[str] = []
        self.truncated = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.skip:
            if tag == self.skip[-1] and tag not in _VOID:
                self.skip.append(tag)
            return
        if tag in _DROP_WITH_CONTENT:
            if tag not in _VOID:
                self.skip.append(tag)
            return
        if tag in _VOID:
            if tag == "br":
                self.stack[-1].children.append(_Element("br"))
            elif tag == "hr":
                self.stack[-1].children.append(_Element("p"))
            return
        if len(self.stack) > MAX_DEPTH:
            self.truncated = True
            return  # unwrap: children attach to the current element
        href = None
        if tag == "a":
            href = next((v for k, v in attrs if k == "href" and v is not None), None)
        element = _Element(tag, href)
        self.stack[-1].children.append(element)
        self.stack.append(element)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and not self.skip and self.stack[-1].tag == tag:
            self.stack.pop()

    def handle_endtag(self, tag: str) -> None:
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.stack[-1].children.append(data)


# --- phase 2: DOM -> safe tree ------------------------------------------------------------


class _Budget:
    def __init__(self) -> None:
        self.nodes = 0
        self.text = 0
        self.truncated = False

    def take_node(self) -> bool:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            self.truncated = True
            return False
        return True

    def take_text(self, text: str) -> str:
        remaining = min(MAX_TEXT_CHARS - self.text, MAX_TEXT_NODE_CHARS)
        if len(text) > remaining:
            self.truncated = True
            text = text[: max(remaining, 0)]
        self.text += len(text)
        return text


def _clean_text(raw: str) -> str:
    text = _INVISIBLE.sub("", raw)
    text = _CONTROL.sub("", text)
    return _WS.sub(" ", text)


class _Converter:
    def __init__(self, budget: _Budget) -> None:
        self.budget = budget

    def inlines(self, element: _Element, in_link: bool = False, depth: int = 0) -> list[Node]:
        out: list[Node] = []
        for child in element.children:
            out.extend(self.inline(child, in_link, depth))
        return out

    def inline(self, node: _Element | str, in_link: bool, depth: int = 0) -> list[Node]:
        """`depth` = number of strong/emphasis/link wrappers already open around `node`."""
        if isinstance(node, str):
            text = strip_contacts(_clean_text(node))
            if not text or not self.budget.take_node():
                return []
            text = self.budget.take_text(text)
            return [{"type": "text", "text": text}] if text else []
        tag = node.tag
        if tag == "br":
            return [{"type": "line_break"}] if self.budget.take_node() else []
        if tag in _STRONG or tag in _EMPHASIS:
            if depth >= MAX_INLINE_DEPTH:
                self.budget.truncated = True
                return self.inlines(node, in_link, depth)  # unwrap: keep the words only
            children = self.inlines(node, in_link, depth + 1)
            if not children or not self.budget.take_node():
                return children
            return [{"type": "strong" if tag in _STRONG else "emphasis", "children": children}]
        if tag == "a":
            if depth >= MAX_INLINE_DEPTH and not in_link:
                self.budget.truncated = True
                return self.inlines(node, True, depth)
            children = self.inlines(node, True, depth + 1)
            href = safe_href(node.href or "")
            if in_link or href is None or not children or not self.budget.take_node():
                return children
            return [{"type": "link", "href": href, "rel": LINK_REL, "children": children}]
        children = self.inlines(node, in_link, depth)
        if tag in _BLOCK_CONTAINERS or tag in _HEADINGS or tag in ("li", "ul", "ol"):
            return [{"type": "text", "text": " "}, *children, {"type": "text", "text": " "}]
        return children

    def blocks(self, element: _Element) -> list[Node]:
        out: list[Node] = []
        pending: list[_Element | str] = []

        def flush() -> None:
            if pending:
                self._paragraph(_Element("p", children=list(pending)), out)
                pending.clear()

        for child in element.children:
            if isinstance(child, str) or not self._is_block(child.tag):
                pending.append(child)
                continue
            flush()
            if child.tag in _HEADINGS:
                children = _trim(self.inlines(child))
                if children and self.budget.take_node():
                    out.append(
                        {"type": "heading", "level": _HEADINGS[child.tag], "children": children}
                    )
            elif child.tag in ("ul", "ol"):
                items = self._items(child)
                if items and self.budget.take_node():
                    out.append({"type": "list", "ordered": child.tag == "ol", "items": items})
            else:
                out.extend(self.blocks(child))
        flush()
        return out

    @staticmethod
    def _is_block(tag: str) -> bool:
        return tag in _BLOCK_CONTAINERS or tag in _HEADINGS or tag in ("ul", "ol", "li")

    def _paragraph(self, element: _Element, out: list[Node]) -> None:
        children = _trim(self.inlines(element))
        if children and self.budget.take_node():
            out.append({"type": "paragraph", "children": children})

    def _items(self, list_element: _Element) -> list[Node]:
        items: list[Node] = []
        for child in list_element.children:
            if isinstance(child, str):
                self._add_item(_Element("li", children=[child]), items)
            elif child.tag in ("ul", "ol"):
                items.extend(self._items(child))
            else:
                nested = [
                    c for c in child.children if isinstance(c, _Element) and c.tag in ("ul", "ol")
                ]
                own = [
                    c
                    for c in child.children
                    if not (isinstance(c, _Element) and c.tag in ("ul", "ol"))
                ]
                self._add_item(_Element("li", children=own), items)
                for sub in nested:
                    items.extend(self._items(sub))
        return items

    def _add_item(self, element: _Element, items: list[Node]) -> None:
        children = _trim(self.inlines(element))
        if children and self.budget.take_node():
            items.append({"children": children})


def _trim(inlines: list[Node]) -> list[Node]:
    """Merge adjacent text nodes, collapse spaces, trim the ends, drop empty text."""
    merged: list[Node] = []
    for node in inlines:
        if node["type"] == "text" and merged and merged[-1]["type"] == "text":
            merged[-1] = {"type": "text", "text": merged[-1]["text"] + node["text"]}
        else:
            merged.append(node)
    out: list[Node] = []
    for node in merged:
        if node["type"] == "text":
            # Re-strip after merging: "jane" + "@acme.com" from two DOM text nodes (H1).
            text = strip_contacts(_WS.sub(" ", node["text"]))
            if out and out[-1]["type"] == "line_break":
                text = text.lstrip()
            if text:
                out.append({"type": "text", "text": text})
        else:
            out.append(node)
    while out and out[0]["type"] == "text" and not out[0]["text"].strip():
        out.pop(0)
    while out and out[-1]["type"] == "text" and not out[-1]["text"].strip():
        out.pop()
    while out and out[-1]["type"] == "line_break":
        out.pop()
    if out and out[0]["type"] == "text":
        out[0] = {"type": "text", "text": out[0]["text"].lstrip()}
    if out and out[-1]["type"] == "text":
        out[-1] = {"type": "text", "text": out[-1]["text"].rstrip()}
    return _flatten_if_contact(out)


def _flatten_if_contact(inlines: list[Node]) -> list[Node]:
    """A contact split across formatting nodes (jane<b></b>@acme.com, +254 7<b>12</b> 345 678)
    is invisible per node. Join the block's text; if it still holds a contact, the block loses
    its formatting and links and becomes one stripped text node (H1)."""
    joined = _WS.sub(" ", _inline_text(inlines)).strip()
    stripped = strip_contacts(joined)
    if stripped == unicodedata.normalize("NFKC", joined):
        return inlines
    return [{"type": "text", "text": stripped}] if stripped else []


def _inline_text(inlines: list[Node]) -> str:
    parts: list[str] = []
    for node in inlines:
        if node["type"] == "text":
            parts.append(node["text"])
        elif node["type"] == "line_break":
            parts.append("\n")
        else:
            parts.append(_inline_text(node["children"]))
    return "".join(parts)


def tree_to_text(blocks: list[Node]) -> str:
    lines: list[str] = []
    for block in blocks:
        if block["type"] == "list":
            lines.append("\n".join(f"- {_inline_text(i['children'])}" for i in block["items"]))
        else:
            lines.append(_inline_text(block["children"]))
    return "\n\n".join(lines)[:MAX_TEXT_CHARS]


@dataclass(frozen=True, slots=True)
class SanitizedHtml:
    blocks: list[Node]
    text: str  # plain text, contacts stripped, capped (DB `description_text`)
    raw_sha256: bytes  # SHA-256 of the raw input; the raw HTML itself is never retained
    truncated: bool


def sanitize_html(raw: str) -> SanitizedHtml:
    digest = hashlib.sha256(raw.encode("utf-8", "surrogatepass")).digest()
    truncated = len(raw) > MAX_INPUT_CHARS
    builder = _DomBuilder()
    builder.feed(raw[:MAX_INPUT_CHARS])
    builder.close()
    budget = _Budget()
    blocks = _Converter(budget).blocks(builder.root)
    text = strip_contacts(tree_to_text(blocks))[:MAX_TEXT_CHARS]  # backstop (H1)
    return SanitizedHtml(
        blocks=blocks,
        text=text,
        raw_sha256=digest,
        truncated=truncated or builder.truncated or budget.truncated,
    )


def to_plain_text(raw: str, max_chars: int = MAX_TEXT_CHARS) -> str:
    """Untrusted HTML or text -> single-spaced plain text with contacts stripped."""
    return _WS.sub(" ", sanitize_html(raw).text).strip()[:max_chars]
