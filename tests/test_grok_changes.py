import json

from codex_sessions.grok_changes import project_edit


def edit_item(path, *, created=False, tool="search_replace"):
    return {"type": "dynamicToolCall", "id": "edit-1", "status": "completed", "tool": tool,
            "contentItems": [{"type": "inputText", "text": json.dumps({"type": "SearchReplace", "EditsApplied": {
                "absolute_path": str(path), "new_string": "hello\n",
                "tool_output_for_prompt_concise": f"The file {path} has been created." if created else "",
                "edits": {"details": [{"old_line": 12, "new_line": 13, "line_prefix": "value: ",
                                      "old_string": "old", "new_string": "new"}]},
            }})}]}


def test_known_grok_file_creation_appears_even_without_git_status(tmp_path):
    file = tmp_path / "local" / "notes.md"
    result = project_edit(edit_item(file, created=True, tool="write"), str(tmp_path))
    assert result == {"id": "edit-1", "type": "fileChange", "status": "completed",
                      "changes": [{"path": "local/notes.md", "kind": {"type": "add"}, "diff": "hello\n"}]}
    assert not file.exists()


def test_grok_hunks_preserve_reported_line_positions_and_prefix(tmp_path):
    quoted = tmp_path / "tests and fixtures" / "notes.md"
    result = project_edit(edit_item(quoted), str(tmp_path))
    change = result["changes"][0]
    assert change["path"] == "tests and fixtures/notes.md"
    assert '''"a/tests and fixtures/notes.md"''' in change["diff"]
    assert "@@ -12 +13 @@" in change["diff"]
    assert "-value: old\n+value: new\n" in change["diff"]


def test_failed_or_external_grok_edits_are_not_reported(tmp_path):
    outside = edit_item(tmp_path.parent / "unrelated.md", created=True, tool="write")
    failed = {**edit_item(tmp_path / "failed.md"), "status": "failed"}
    assert project_edit(outside, str(tmp_path)) is outside
    assert project_edit(failed, str(tmp_path)) is failed
