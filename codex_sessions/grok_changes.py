"""Project completed Grok file tool results into the shared change format."""
import difflib
import json
import os
import re
from pathlib import Path

EDIT_TOOLS = frozenset({"write", "write_file", "edit", "edit_file", "search_replace", "str_replace", "apply_patch"})
HUNK_START = re.compile(r"^@@ -(\d+)(,\d+)? \+(\d+)(,\d+)? @@")


def applied_edit(item):
    if (item.get("type") != "dynamicToolCall" or item.get("status") != "completed"
            or item.get("tool") not in EDIT_TOOLS):
        return None
    for block in item.get("contentItems") or []:
        value = block.get("text") if isinstance(block, dict) else None
        if not isinstance(value, str) or len(value) > 4 * 1024 * 1024:
            continue
        try:
            result = json.loads(value)
        except ValueError:
            continue
        if isinstance(result, dict) and result.get("type") == "SearchReplace":
            edit = result.get("EditsApplied")
            if isinstance(edit, dict):
                return edit
    return None


def edit_hunk(detail):
    if not isinstance(detail, dict):
        return []
    before, after = detail.get("old_string"), detail.get("new_string")
    old_line, new_line = detail.get("old_line"), detail.get("new_line")
    if (not isinstance(before, str) or not isinstance(after, str)
            or type(old_line) is not int or type(new_line) is not int or min(old_line, new_line) < 1):
        return []
    prefix = detail.get("line_prefix")
    if isinstance(prefix, str) and prefix:
        before, after = prefix + before, prefix + after
    rows = list(difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm=""))
    return [HUNK_START.sub(
        lambda match: f"@@ -{int(match[1]) + old_line - 1}{match[2] or ''} +{int(match[3]) + new_line - 1}{match[4] or ''} @@",
        row,
    ) for row in rows[2:]]


def project_edit(item, cwd):
    edit = applied_edit(item)
    absolute = edit.get("absolute_path") if edit else None
    if not cwd or not isinstance(absolute, str) or not Path(absolute).is_absolute():
        return item
    root = Path(os.path.abspath(cwd))
    target = Path(os.path.abspath(absolute))
    if target == root or not target.is_relative_to(root):
        return item
    relative = target.relative_to(root)
    if any(part.lower() == ".git" for part in relative.parts):
        return item
    path = relative.as_posix()
    created = edit.get("tool_output_for_prompt_concise") == f"The file {absolute} has been created."
    if created and isinstance(edit.get("new_string"), str):
        kind, diff = "add", edit["new_string"]
    else:
        kind, diff = "update", ""
        edits = edit.get("edits")
        details = edits.get("details") if isinstance(edits, dict) else None
        hunks = [line for detail in details for line in edit_hunk(detail)] if isinstance(details, list) else []
        if hunks:
            old, new = "a/" + path, "b/" + path
            if any(char.isspace() or char in '\\"' for char in path):
                old, new = json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)
            diff = "\n".join([f"diff --git {old} {new}", f"--- {old}", f"+++ {new}", *hunks, ""])
    return {"id": item["id"], "type": "fileChange", "status": "completed",
            "changes": [{"path": path, "kind": {"type": kind}, "diff": diff}]}
