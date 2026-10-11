"""Strict stdlib HTML allowlist sanitizer for email signatures and similar rich text."""

from __future__ import annotations

import html
from html.parser import HTMLParser
from urllib.parse import urlparse

_ALLOWED_TAGS = frozenset(
    {
        "a",
        "b",
        "br",
        "div",
        "em",
        "hr",
        "i",
        "img",
        "li",
        "ol",
        "p",
        "small",
        "span",
        "strong",
        "sub",
        "sup",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "u",
        "ul",
    }
)
_VOID_TAGS = frozenset({"br", "hr", "img"})
_DROP_CONTENT_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "svg", "math"})
_ALLOWED_ATTRS: dict[str, frozenset[str]] = {
    "a": frozenset({"href", "title", "target", "rel"}),
    "img": frozenset({"src", "alt", "width", "height"}),
    "table": frozenset({"cellpadding", "cellspacing", "border", "width"}),
    "td": frozenset({"colspan", "rowspan", "align", "valign", "width"}),
    "th": frozenset({"colspan", "rowspan", "align", "valign", "width"}),
}
_SAFE_URL_SCHEMES = frozenset({"http", "https", "mailto", "tel"})
_SAFE_IMG_SCHEMES = frozenset({"http", "https"})


def _is_safe_url(value: str, *, allow_mailto: bool = True) -> bool:
    cleaned = value.strip()
    if not cleaned:
        return False
    # Strip control characters / whitespace obfuscation like "java\tscript:".
    compact = "".join(ch for ch in cleaned if ord(ch) > 0x20).lower()
    parsed = urlparse(compact)
    if not parsed.scheme:
        return not compact.startswith("//")
    allowed = _SAFE_URL_SCHEMES if allow_mailto else _SAFE_IMG_SCHEMES
    return parsed.scheme in allowed


class _AllowlistHTMLSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._drop_depth = 0
        self._open_tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l in _DROP_CONTENT_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth > 0 or tag_l not in _ALLOWED_TAGS:
            return

        allowed = _ALLOWED_ATTRS.get(tag_l, frozenset())
        safe_attrs: list[str] = []
        has_target_blank = False
        has_rel = False
        for raw_name, raw_val in attrs:
            if not raw_name:
                continue
            name = raw_name.lower()
            if name.startswith("on") or name not in allowed:
                continue
            val = (raw_val or "").strip()
            if name == "href":
                if not _is_safe_url(val, allow_mailto=True):
                    continue
            elif name == "src":
                if not _is_safe_url(val, allow_mailto=False):
                    continue
            elif name == "target":
                if val.lower() not in {"_blank", "_self"}:
                    continue
                if val.lower() == "_blank":
                    has_target_blank = True
            elif name == "rel":
                has_rel = True
            elif name in {
                "width",
                "height",
                "colspan",
                "rowspan",
                "cellpadding",
                "cellspacing",
                "border",
            }:
                if not val.isdigit():
                    continue
            elif name in {"align", "valign"}:
                if val.lower() not in {
                    "left",
                    "center",
                    "right",
                    "justify",
                    "top",
                    "middle",
                    "bottom",
                }:
                    continue
            safe_attrs.append(f' {name}="{html.escape(val, quote=True)}"')

        if tag_l == "a" and has_target_blank and not has_rel:
            safe_attrs.append(' rel="noopener noreferrer"')

        attr_str = "".join(safe_attrs)
        if tag_l in _VOID_TAGS:
            self._out.append(f"<{tag_l}{attr_str} />")
        else:
            self._out.append(f"<{tag_l}{attr_str}>")
            self._open_tags.append(tag_l)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l in _DROP_CONTENT_TAGS or self._drop_depth > 0 or tag_l not in _ALLOWED_TAGS:
            return
        if tag_l in _VOID_TAGS:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in _DROP_CONTENT_TAGS:
            if self._drop_depth > 0:
                self._drop_depth -= 1
            return
        if self._drop_depth > 0 or tag_l not in _ALLOWED_TAGS or tag_l in _VOID_TAGS:
            return
        if tag_l in self._open_tags:
            while self._open_tags:
                top = self._open_tags.pop()
                self._out.append(f"</{top}>")
                if top == tag_l:
                    break

    def handle_data(self, data: str) -> None:
        if self._drop_depth == 0:
            self._out.append(html.escape(data, quote=False))

    def get_html(self) -> str:
        while self._open_tags:
            self._out.append(f"</{self._open_tags.pop()}>")
        return "".join(self._out)


def sanitize_signature_html(raw_html: str | None) -> str | None:
    """Sanitize email signature HTML using a strict tag/attribute/scheme allowlist."""
    if raw_html is None:
        return None
    if not raw_html.strip():
        return ""
    parser = _AllowlistHTMLSanitizer()
    parser.feed(raw_html)
    parser.close()
    return parser.get_html()
