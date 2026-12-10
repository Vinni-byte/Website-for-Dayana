"""Validate the editor's document format and render only supported markup."""

import json
from urllib.parse import urlsplit

from markupsafe import Markup, escape


CHILDREN = {
    "doc": {"paragraph", "heading", "bulletList", "orderedList", "blockquote"},
    "paragraph": {"text", "hardBreak"},
    "heading": {"text", "hardBreak"},
    "blockquote": {"paragraph", "heading", "bulletList", "orderedList", "blockquote"},
    "bulletList": {"listItem"},
    "orderedList": {"listItem"},
    "listItem": {"paragraph", "heading", "bulletList", "orderedList", "blockquote"},
}
TAGS = {
    "paragraph": "p", "blockquote": "blockquote", "bulletList": "ul",
    "orderedList": "ol", "listItem": "li",
}


def safe_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        return False
    if any(ord(char) <= 32 or ord(char) == 127 for char in value) or "\\" in value:
        return False
    try:
        url = urlsplit(value)
        return url.scheme in {"http", "https"} and bool(url.hostname) and url.username is None
    except ValueError:
        return False


def from_plain(text):
    return {"type": "doc", "content": [
        {"type": "paragraph", **({"content": [{"type": "text", "text": line}]} if line else {})}
        for line in text.split("\n")
    ]}


def parse_document(raw):
    if len(raw) > 180000:
        raise ValueError("This article has too much formatting.")
    nodes = 0

    def clean(node, allowed, depth=0):
        nonlocal nodes
        nodes += 1
        if depth > 12 or nodes > 12000 or not isinstance(node, dict):
            raise ValueError
        kind = node.get("type")
        if not isinstance(kind, str) or kind not in allowed:
            raise ValueError
        result = {"type": kind}
        if kind == "text":
            text = node.get("text")
            if not isinstance(text, str) or not text:
                raise ValueError
            result["text"] = text
            marks = node.get("marks", [])
            if not isinstance(marks, list) or len(marks) > 3:
                raise ValueError
            clean_marks = []
            for mark in marks:
                if not isinstance(mark, dict):
                    raise ValueError
                name = mark.get("type")
                if name in ("bold", "italic"):
                    clean_marks.append({"type": name})
                elif name == "link" and isinstance(mark.get("attrs"), dict) and safe_url(mark["attrs"].get("href")):
                    clean_marks.append({"type": "link", "attrs": {"href": mark["attrs"]["href"]}})
                else:
                    raise ValueError
            if clean_marks:
                result["marks"] = clean_marks
            return result
        if kind == "hardBreak":
            return result

        children = node.get("content", [])
        if not isinstance(children, list):
            raise ValueError
        if kind not in ("paragraph", "heading") and not children:
            raise ValueError
        result["content"] = [clean(child, CHILDREN[kind], depth + 1) for child in children]
        if kind == "listItem" and result["content"][0]["type"] != "paragraph":
            raise ValueError
        attrs = node.get("attrs") or {}
        if not isinstance(attrs, dict):
            raise ValueError
        if kind == "heading":
            level = attrs.get("level")
            if type(level) is not int or level not in (2, 3):
                raise ValueError
            result["attrs"] = {"level": level}
        elif kind == "orderedList":
            start = attrs.get("start", 1)
            if type(start) is not int or not 1 <= start <= 10000:
                raise ValueError
            result["attrs"] = {"start": start}
        return result

    try:
        document = clean(json.loads(raw), {"doc"})
    except (ValueError, RecursionError):
        raise ValueError("Use supported formatting and full http or https links.") from None
    text = plain_text(document).strip()
    try:
        json.dumps(document, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("This article contains unsupported characters.") from None
    if len(text) > 40000:
        raise ValueError("Keep the text to 40,000 characters or fewer.")
    return document, text


def plain_text(node):
    kind = node["type"]
    if kind == "text":
        return node["text"]
    if kind == "hardBreak":
        return "\n"
    separator = "" if kind in ("paragraph", "heading") else "\n"
    return separator.join(plain_text(child) for child in node.get("content", []))


def render_document(raw):
    if not raw:
        return None
    document, _ = parse_document(raw)

    def render(node):
        kind = node["type"]
        if kind == "text":
            text = escape(node["text"])
            for mark in reversed(node.get("marks", [])):
                if mark["type"] == "link":
                    text = Markup('<a href="{}" rel="noopener noreferrer">{}</a>').format(mark["attrs"]["href"], text)
                else:
                    tag = "strong" if mark["type"] == "bold" else "em"
                    text = Markup(f"<{tag}>{{}}</{tag}>").format(text)
            return text
        if kind == "hardBreak":
            return Markup("<br>")
        content = Markup("").join(render(child) for child in node.get("content", []))
        if kind == "doc":
            return content
        tag = f'h{node["attrs"]["level"]}' if kind == "heading" else TAGS[kind]
        if kind == "orderedList":
            return Markup('<ol start="{}">{}</ol>').format(node["attrs"]["start"], content)
        return Markup(f"<{tag}>{{}}</{tag}>").format(content)

    return render(document)
