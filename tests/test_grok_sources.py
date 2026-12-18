import json
from pathlib import Path

from codex_sessions.grok_events import GrokEvents, classify_tool, image_payloads
from codex_sessions.grok_sources import companions, evidence, resolve_path
from codex_sessions.server import _path_message, source_items


def test_mcp_wrapper_and_image_bytes_keep_their_dashboard_shape():
    classified = classify_tool("use_tool", {"tool_name": "playwright__browser_take_screenshot", "tool_input": {}})
    assert classified["type"] == "mcpToolCall"
    assert (classified["server"], classified["tool"]) == ("playwright", "browser_take_screenshot")
    images = image_payloads([
        {"type": "content", "content": {"type": "image", "data": "abc", "mimeType": "image/png"}},
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "def"}},
    ])
    assert images == [
        {"type": "image", "data": "abc", "mimeType": "image/png"},
        {"type": "image", "data": "def", "mimeType": "image/jpeg"},
    ]


def test_tool_evidence_becomes_files_images_and_links_without_the_output_text(tmp_path):
    shot = tmp_path / ".playwright-mcp" / "shot.png"
    item = {
        "id": "call-1", "type": "dynamicToolCall", "tool": "use_tool", "status": "completed",
        "arguments": {"tool_name": "playwright__browser_take_screenshot", "tool_input": {"filename": "SECRET"}},
        "contentItems": [{"type": "inputText", "text":
            'PRIVATE OUTPUT\n- [Screenshot of full page](.playwright-mcp/shot.png)\nSee https://example.com/docs'}],
    }
    files, images, links = evidence(item, str(tmp_path))
    assert files == []
    assert images == [str(shot.resolve())]
    assert links == ["https://example.com/docs"]
    assert "PRIVATE" not in json.dumps(companions(item, images, links))
    read = {"id": "read-1", "type": "dynamicToolCall", "tool": "read_file",
            "arguments": {"target_file": str(tmp_path / "notes.md")},
            "contentItems": [{"type": "inputText", "text": "https://secret.example/internal PRIVATE"}]}
    files, images, links = evidence(read, str(tmp_path))
    assert files == [str((tmp_path / "notes.md").resolve())]
    assert images == [] and links == []


def test_windows_paths_normalize_to_basename_labels_without_file_text(tmp_path):
    notes = r"C:\repo\notes.md"
    older = r"C:\repo\older.md"
    resolved = resolve_path(notes, tmp_path)
    assert resolved and Path(resolved).name == "notes.md"
    assert resolved == resolve_path("C:/repo/notes.md", tmp_path)
    assert resolve_path(r".playwright-mcp\shot.png", tmp_path) == resolve_path(".playwright-mcp/shot.png", tmp_path)
    message = _path_message({"id": "t:edit", "turn_id": "t"}, [older, "/repo/notes.md"])
    assert message["text"] == f"[older.md]({older})\n[notes.md](/repo/notes.md)"
    files, images, links = evidence({
        "id": "read-1", "type": "dynamicToolCall", "tool": "read_file",
        "arguments": {"target_file": notes},
        "contentItems": [{"type": "inputText", "text": "SECRET FILE BODY"}],
    }, tmp_path)
    assert files == [resolved] and images == [] and links == []
    assert "SECRET" not in json.dumps((files, images, links))
    projected = source_items([{
        "id": "t:read", "turn_id": "t", "type": "dynamicToolCall", "tool": "read_file",
        "arguments": {"target_file": r"C:\repo\SECRET.txt"},
        "contentItems": [{"type": "inputText", "text": "PRIVATE FILE BODY"}],
        "public_paths": [notes],
    }], include_changes=False)
    assert projected == [{"id": "t:read:file", "type": "agentMessage", "turn_id": "t", "text": f"[notes.md]({notes})"}]
    assert "PRIVATE" not in json.dumps(projected) and "SECRET" not in json.dumps(projected)


def test_source_projection_publishes_tool_paths_and_hides_tool_text():
    projected = source_items([{
        "id": "t:read", "turn_id": "t", "type": "dynamicToolCall", "tool": "read_file",
        "arguments": {"target_file": "/repo/SECRET.txt"},
        "contentItems": [{"type": "inputText", "text": "PRIVATE FILE BODY"}],
        "public_paths": ["/repo/notes.md"],
    }], include_changes=False)
    assert projected == [{"id": "t:read:file", "type": "agentMessage", "turn_id": "t", "text": "[notes.md](/repo/notes.md)"}]
    assert "PRIVATE" not in json.dumps(projected) and "SECRET" not in json.dumps(projected)


def test_acp_child_updates_follow_the_spawn_call():
    events = GrokEvents("parent")
    events.feed({"type": "acp_update", "session_id": "parent-session", "update": {
        "sessionUpdate": "tool_call", "toolCallId": "spawn-1", "title": "spawn_subagent",
        "rawInput": {"description": "Review sources", "prompt": "Check media."}, "status": "in_progress",
    }}, "parent-session")
    events.feed({"type": "acp_update", "session_id": "child-session", "update": {
        "sessionUpdate": "agent_message_chunk", "parentToolCallId": "spawn-1",
        "content": {"type": "text", "text": "Subagent report"},
    }}, "parent-session")
    child = events.children["spawn-1"]
    assert child.child_name == "Review sources"
    assert any(item.get("text") == "Subagent report" for item in child.items.values())
