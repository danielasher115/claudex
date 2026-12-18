"""Turn Grok tool results into the file, image, and link records the dashboard already shows."""
import re
from pathlib import Path

from .grok_events import tool_text


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
PATH_KEYS = {"path", "file_path", "target_file", "absolute_path"}
WEB_TOOLS = {"web_fetch", "web_search", "webfetch", "websearch"}
MARKDOWN_TARGET = re.compile(r"\[[^\]\n]{0,200}\]\(([^)\s]+)\)")
URL = re.compile(r"https?://[^\s<>\"')\]]+")


def clean_url(value):
    url = value.strip().rstrip(".,;")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1]
    if not url.lower().startswith(("http://", "https://")) or len(url) > 2000:
        return None
    return url


def resolve_path(value, cwd):
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 4096 or "\x00" in text or "\n" in text or "\\" in text[1:]:
        return None
    if "://" in text or text.startswith(("#", "?")):
        return None
    path = Path(text)
    if not path.is_absolute():
        if cwd is None or text.startswith("~"):
            return None
        path = Path(cwd) / path
    try:
        return str(path.resolve())
    except OSError:
        return None


def _add(bucket, value, limit):
    if value and value not in bucket and len(bucket) < limit:
        bucket.append(value)


def _keyed_paths(value, add, depth=0):
    if depth > 6:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if key in PATH_KEYS:
                add(item)
            elif key in ("url", "link", "href"):
                continue
            else:
                _keyed_paths(item, add, depth + 1)
    elif isinstance(value, list) and depth < 4:
        for item in value[:32]:
            _keyed_paths(item, add, depth + 1)


def _output(item):
    parts = []
    for key in ("contentItems", "aggregatedOutput", "result"):
        value = item.get(key)
        if value:
            parts.append(tool_text(value.get("content") if isinstance(value, dict) and "content" in value else value))
    return "\n".join(parts)[:200_000]


def linked_tool(item):
    tool = str(item.get("tool") or "")
    folded = tool.casefold()
    return (item.get("type") == "mcpToolCall" or folded in {"use_tool", "calldynamictool"}
            or "__" in tool or folded in WEB_TOOLS)


def evidence(item, cwd):
    """Public file paths, image paths, and fetched links. Tool output text stays out."""
    files, images, links = [], [], []

    def add_path(value):
        resolved = resolve_path(value, cwd)
        if not resolved:
            return
        _add(images if Path(resolved).suffix.lower() in IMAGE_SUFFIXES else files, resolved, 20)

    arguments = item.get("arguments")
    if isinstance(arguments, dict):
        _keyed_paths(arguments, add_path)
        if str(item.get("tool") or "").casefold() in WEB_TOOLS:
            for key in ("url", "link", "href"):
                found = clean_url(arguments[key]) if isinstance(arguments.get(key), str) else None
                _add(links, found, 15)
    for change in item.get("changes") or []:
        if isinstance(change, dict):
            add_path(change.get("path"))
    if linked_tool(item):
        text = _output(item)
        for match in MARKDOWN_TARGET.finditer(text):
            target = match.group(1)
            if target.lower().startswith("http"):
                _add(links, clean_url(target), 15)
            else:
                add_path(target)
        for match in URL.finditer(text):
            _add(links, clean_url(match.group(0)), 15)
    return files, images, links


def companions(item, images, links):
    identity = item.get("id")
    if not isinstance(identity, str):
        return []
    found = [{"id": f"{identity}:image:{index}", "type": "imageView", "path": path} for index, path in enumerate(images)]
    if links:
        found.append({"id": f"{identity}:links", "type": "webSearch", "results": [{"url": url} for url in links]})
    return found
