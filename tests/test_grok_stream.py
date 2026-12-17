from codex_sessions.context_usage import pending_grok_usage
from codex_sessions.grok_events import GrokEvents


def event(stream, kind, **values):
    stream.feed({"type": "stream_event", "event": {"type": kind, **values}}, "session")


def test_grok_messages_stream_reconciles_deltas_with_the_completed_response():
    stream = GrokEvents("Check the example.")
    event(stream, "message_start", message={"id": "live", "usage": {"input_tokens": 20, "cache_read_input_tokens": 5}})
    event(stream, "content_block_start", index=0, content_block={"type": "thinking", "thinking": ""})
    event(stream, "content_block_delta", index=0, delta={"type": "thinking_delta", "thinking": "Find the file"})
    event(stream, "content_block_stop", index=0)
    event(stream, "content_block_start", index=1, content_block={"type": "text", "text": ""})
    event(stream, "content_block_delta", index=1, delta={"type": "text_delta", "text": "Reading"})
    event(stream, "content_block_delta", index=1, delta={"type": "text_delta", "text": " now"})
    event(stream, "content_block_stop", index=1)
    event(stream, "content_block_start", index=2, content_block={
        "type": "tool_use", "name": "run_terminal_command", "id": "call", "input": {},
    })
    event(stream, "content_block_delta", index=2, delta={"type": "input_json_delta", "partial_json": '{"command":'})
    assert stream.items["call"]["arguments"] == {}
    event(stream, "content_block_delta", index=2, delta={"type": "input_json_delta", "partial_json": '"pwd"}'})
    event(stream, "content_block_stop", index=2)
    assert stream.items["call"]["command"] == "pwd"
    assert stream.items["call"]["status"] == "inProgress"
    event(stream, "message_delta", usage={"output_tokens": 4})
    assert stream.usage["last"]["total_tokens"] == 29
    event(stream, "message_stop")

    stream.feed({"type": "assistant", "message": {"id": "canonical", "stop_reason": "tool_use", "content": [
        {"type": "thinking", "thinking": "Find the file"},
        {"type": "text", "text": "Reading now"},
        {"type": "tool_use", "name": "run_terminal_command", "id": "call", "input": {"command": "pwd"}},
    ]}}, "session")
    stream.feed({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "call", "content": "/workspace"},
    ]}}, "session")
    assert [item["text"] for item in stream.items.values() if item["type"] == "agentMessage"] == ["Reading now"]
    assert stream.items["call"]["aggregatedOutput"] == "/workspace"
    assert stream.items["call"]["status"] == "completed"

    event(stream, "message_start", message={"id": "empty"})
    event(stream, "message_stop")
    event(stream, "message_start", message={"id": "next"})
    event(stream, "content_block_start", index=0, content_block={"type": "text", "text": "Done"})
    assert [item["text"] for item in stream.items.values() if item["type"] == "agentMessage"] == ["Reading now", "Done"]


def test_grok_keeps_reported_model_window_separate_from_aggregate_usage():
    stream = GrokEvents("Check the example.")
    stream.feed({"type": "system", "subtype": "init", "session_id": "session", "model": "grok"}, "session")
    stream.feed({"type": "system", "subtype": "compact_boundary", "uuid": "boundary"}, "session")
    stream.feed({"type": "result", "usage": {"input_tokens": 100, "output_tokens": 10},
                 "modelUsage": {"grok": {"contextWindow": 256000}, "worker": {"contextWindow": 2000}}}, "session")
    assert stream.items["boundary"]["type"] == "contextCompaction"
    assert stream.usage["kind"] == "grok_turn"
    assert stream.usage["last"]["total_tokens"] == 110
    assert stream.usage["model_context_window"] == 256000


def test_grok_pending_estimate_covers_visible_messages_only():
    usage = pending_grok_usage([
        {"type": "userMessage", "content": [{"type": "text", "text": "abcd"}]},
        {"type": "agentMessage", "text": "efghijkl"},
        {"type": "commandExecution", "aggregatedOutput": "ignored" * 500},
    ])
    assert usage == {"kind": "grok_pending", "estimated_tokens": 3}
