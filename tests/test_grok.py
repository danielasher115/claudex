import asyncio
import base64
import json
import subprocess
import sys
import uuid

import pytest
from PIL import Image

from codex_sessions.context_usage import pending_grok_usage
from codex_sessions.grok import Grok
from codex_sessions.gateway import Gateway
from codex_sessions.mcp import TASKS, VERSION, Bridge
from codex_sessions.platform import quiet_process_options
from codex_sessions.server import source_items


FIXTURE = '''
import json
import sys
import time
from pathlib import Path

args = sys.argv[1:]
cwd = Path(args[args.index("--cwd") + 1])
sandbox = args[args.index("--sandbox") + 1]
initial_mode = "auto" if sandbox == "workspace" else "dontAsk"
expected_mode = ("dontAsk" if initial_mode == "auto" else "auto") if "--resume" in args else initial_mode
assert args[args.index("--permission-mode") + 1] == expected_mode
allows = {args[index + 1] for index, arg in enumerate(args) if arg == "--allow"}
assert allows == ({"Edit(./**)", "Write(./**)", "Task"} if sandbox == "workspace" else set())
assert "MCPTool(claudex__*)" in args
prompt = Path(args[args.index("--prompt-file") + 1]).read_text(encoding="utf-8")
resume = "--resume" in args
session_id = args[args.index("--resume" if resume else "--session-id") + 1]

def emit(kind, **values):
    print(json.dumps({"type": kind, "session_id": session_id, **values}), flush=True)

model = args[args.index("--model") + 1] if "--model" in args else "grok-native-fixture"
emit("system", subtype="init", model=model, skills=["workspace-review"],
     mcp_servers=[{"name": "workspace_docs", "status": "connected"}])

state = cwd / (session_id + ".session")
if resume:
    assert "Check the earlier file" in prompt
    assert model == "grok-alternate" and args[args.index("--reasoning-effort") + 1] == "xhigh"
    emit("result", subtype="success", result="Resumed " + state.read_text())
else:
    assert "Project rule: protect the domain boundary" in prompt
    assert "Remember the tests use a fixture" in prompt
    assert "workspace-review" in prompt and "SKILL.md" in prompt
    assert "Keep the changes small" in prompt
    emit("stream_event", event={"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
    emit("stream_event", event={"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Reading the fixture"}})
    deadline = time.monotonic() + 15
    while not (cwd / "release").exists():
        assert time.monotonic() < deadline
        time.sleep(.05)
    tool = {"type": "tool_use", "id": "read-1", "name": "read_file", "input": {"path": "example.txt"}}
    emit("assistant", message={"stop_reason": "tool_use", "content": [{"type": "text", "text": "Reading the fixture"}, tool]})
    marker = (cwd / "example.txt").read_text()
    emit("user", message={"content": [{"type": "tool_result", "tool_use_id": "read-1", "content": marker}]})
    task = {"type": "tool_use", "id": "delegate-1", "name": "Agent", "input": {"description": "Review sources", "prompt": "Check media."}}
    emit("assistant", message={"stop_reason": "tool_use", "content": [task]})
    screenshot = {"type": "tool_use", "id": "screenshot", "name": "workspace_docs__capture", "input": {}}
    emit("assistant", parent_tool_use_id="delegate-1", message={"stop_reason": "tool_use", "content": [screenshot]})
    emit("user", parent_tool_use_id="delegate-1", message={"content": [{"type": "tool_result", "tool_use_id": "screenshot",
         "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": (cwd / "image.b64").read_text()}}]}]})
    emit("assistant", parent_tool_use_id="delegate-1", message={"stop_reason": "end_turn", "content": [{"type": "text", "text": "Subagent report"}]})
    emit("user", message={"content": [{"type": "tool_result", "tool_use_id": "delegate-1", "content": "Subagent report"}]})
    emit("assistant", message={"stop_reason": "end_turn", "content": [{"type": "text", "text": marker}]})
    (cwd / "example.txt").write_text("updated by a Grok tool")
    ignored = cwd / "local" / "notes.md"
    ignored.parent.mkdir()
    ignored.write_text("recorded native edit")
    emit("assistant", message={"stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": "write-ignored", "name": "write",
         "input": {"file_path": str(ignored), "content": "recorded native edit"}},
    ]})
    emit("user", message={"content": [{"type": "tool_result", "tool_use_id": "write-ignored",
         "content": json.dumps({"type": "SearchReplace", "EditsApplied": {
            "absolute_path": str(ignored), "new_string": "recorded native edit",
            "tool_output_for_prompt_concise": f"The file {ignored} has been created.",
         }})}]})
    state.write_text(marker)
    emit("result", subtype="success", result=marker,
         usage={"input_tokens": 10, "cache_read_input_tokens": 20, "output_tokens": 5})
'''


@pytest.mark.parametrize("sandbox", [
    "danger-full-access",
    pytest.param("workspace-write", marks=pytest.mark.skipif(sys.platform == "win32", reason="Grok workspace sandbox needs WSL or Unix")),
])
def test_grok_stream_tools_mcp_queue_and_resume_after_gateway_restart(tmp_path, monkeypatch, sandbox):
    program = tmp_path / "headless.py"
    program.write_text(FIXTURE, encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "example.txt").write_text("native marker", encoding="utf-8")
    Image.new("RGB", (4, 4)).save(workspace / "shot.png")
    (workspace / "image.b64").write_bytes(base64.b64encode((workspace / "shot.png").read_bytes()))
    (workspace / ".gitignore").write_text("local/\n", encoding="utf-8")
    for args in (("init", "-q"), ("add", "example.txt", ".gitignore"), ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "Initial")):
        subprocess.run(["git", "-C", str(workspace), *args], check=True, capture_output=True, **quiet_process_options())
    monkeypatch.setattr(Grok, "executable", staticmethod(lambda: sys.executable))
    real_spawn = asyncio.create_subprocess_exec

    async def spawn(executable, *args, **options):
        if "--output-format" in args:
            return await real_spawn(executable, str(program), *args, **options)
        return await real_spawn(executable, *args, **options)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)

    async def test():
        home, socket, data = tmp_path / "home", tmp_path / "unused.sock", tmp_path / "data"
        gateway = Gateway(home, socket, data)

        async def fail_codex(*args):
            raise AssertionError("Grok turns must not connect to the Codex app-server")

        gateway.rpc.connect = fail_codex
        bridge = Bridge(gateway.protocol.dispatch)

        async def request(method, params):
            meta = {"io.modelcontextprotocol/protocolVersion": VERSION,
                    "io.modelcontextprotocol/clientCapabilities": {"extensions": {TASKS: {}}}}
            response = await bridge.handle({"jsonrpc": "2.0", "id": 1, "method": method,
                                            "params": {**params, "_meta": meta}})
            result = response["result"]
            assert not result.get("isError"), result
            return result

        async def call(name, arguments):
            result = await request("tools/call", {"name": name, "arguments": arguments})
            return result if result.get("resultType") == "task" else result["structuredContent"]

        try:
            catalog = await call("models_list", {"provider": "grok"})
            assert catalog["providers"][0]["available"]
            launch = await call("agents_launch", {
                "provider": "grok", "prompt": "Read the fixture", "cwd": str(workspace),
                "sandbox": sandbox, "session_summary": "Keep the changes small",
                **({"permission_mode": "auto"} if sandbox == "workspace-write" else {}),
                "context": {"provider": "claude",
                            "instructions": [{"source": "CLAUDE.md", "text": "Project rule: protect the domain boundary"}],
                            "memories": [{"source": "MEMORY.md", "text": "Remember the tests use a fixture"}],
                            "skills": [{"name": "workspace-review", "path": str(workspace / "SKILL.md")}]},
            })
            assert launch["resultType"] == "task"
            task_id = launch["taskId"]
            launch_meta = launch["_meta"]["codexSessions"]
            session_id, turn_id = launch_meta["threadId"], launch_meta["turnId"]
            assert launch_meta["provider"] == "grok"
            assert launch_meta["inheritedContext"] == {
                "enabled": True, "handoff": "workspace", "instruction_files": 1, "memory_files": 1, "skills": 1,
                "conversation_messages": 0,
            }
            async with asyncio.timeout(10):
                while True:
                    current = await gateway.page(session_id, compact=True)
                    if any(item.get("text") == "Reading the fixture" for item in current["items"]):
                        break
                    await asyncio.sleep(.05)
            assert (await gateway.session(session_id))["active_turn_id"] == turn_id
            prompts = gateway.grok.recent_prompts(session_id)
            assert len(prompts) == 1 and prompts[0]["type"] == "userMessage"
            assert pending_grok_usage(prompts)["estimated_tokens"] > 0
            staged = await call("agents_set_model", {"thread_id": session_id, "model": "grok-alternate", "effort": "xhigh"})
            assert staged["applies_to"] == "next_turn"
            assert (await gateway.session(session_id))["model"] == "grok-native-fixture"
            initial_mode = "auto" if sandbox == "workspace-write" else "dontAsk"
            next_mode = "dontAsk" if initial_mode == "auto" else "auto"
            permission = await call("agents_set_model", {"thread_id": session_id, "permission_mode": next_mode})
            assert permission == {"thread_id": session_id, "applies_to": "next_turn", "permission_mode": next_mode}
            settings = await call("agents_status", {"thread_id": session_id})
            assert (settings["permission_mode"], settings["next_permission_mode"]) == (initial_mode, next_mode)
            active = await request("tasks/get", {"taskId": task_id})
            assert active["status"] == "working"
            followup = await call("agents_send", {"thread_id": session_id, "text": "Check the earlier file"})
            delivery = followup["_meta"]["codexSessions"]
            assert (delivery["deliveryMode"], delivery["deliveryStatus"]) == ("queue", "queued")
            queued = next(message for message in (await gateway.session(session_id))["messages"] if message["id"] == delivery["messageId"])
            await gateway.start_queued(queued)
            assert (await gateway.session(session_id))["active_turn_id"] == turn_id
            with pytest.raises(ValueError, match="Grok follow-ups"):
                await gateway.send(session_id, {"text": "Do it now", "mode": "steer", "request_id": str(uuid.uuid4())})
            (workspace / "release").touch()
            first = await call("agents_wait", {"thread_id": session_id, "turn_id": turn_id, "timeout_seconds": 10})
            assert (first["status"], first["report"]) == ("completed", "native marker")
            result = await request("tasks/get", {"taskId": task_id})
            assert result["result"]["structuredContent"]["report"] == "native marker"
            assert result["_meta"]["codexSessions"]["inheritedContext"] == launch_meta["inheritedContext"]
            blocked_turn = str(uuid.uuid4())
            gateway.db.execute("INSERT INTO grok_turns VALUES (?, ?, ?, ?, 'failed', ?)",
                               (blocked_turn, session_id, 1, 2, "Generic execution error"))
            blocked = {"id": "blocked", "type": "dynamicToolCall", "status": "failed", "tool": "web_fetch",
                       "contentItems": [{"type": "inputText", "text": "This non-interactive session cannot ask you to approve this action."}]}
            gateway.db.execute("INSERT INTO grok_items VALUES (?, ?, ?, ?)", (session_id, blocked_turn, blocked["id"], json.dumps(blocked)))
            gateway.db.commit()
            task = await request("tasks/get", {"taskId": f"c1:r:{session_id}:{blocked_turn}:1000"})
            assert task["status"] == "failed" and "web_fetch required approval" in task["statusMessage"]
            reason = task["result"]["structuredContent"]["permission_block"]
            assert (reason["tool"], reason["state"]) == ("web_fetch", "turn_ended")
            history = await gateway.page(session_id, compact=True)
            assert len([item for item in history["items"] if item.get("text") == "Reading the fixture"]) == 1
            tool = next(item for item in history["items"] if item.get("tool") == "read_file")
            assert tool["status"] == "completed" and tool["contentItems"][0]["text"] == "native marker"
            assert any("+updated by a Grok tool" in (item.get("workspace_diff") or "") for item in history["items"])
            assert all("local/notes.md" not in (item.get("workspace_diff") or "") for item in history["items"])
            assert any(item.get("type") == "fileChange" and item["changes"][0]["path"] == "local/notes.md"
                       for item in source_items(history["items"]))
            assert first["changed_files"] == [{"path": "local/notes.md", "kind": {"type": "add"}, "diff_available": True}]
            child_id = next(item["agentThreadId"] for item in history["items"] if item["type"] == "subAgentActivity")
            assert gateway.grok.lineage()[child_id]["native_parent_id"] == session_id
            child = await gateway.session(child_id)
            assert child["status"] == "saved" and not child["can_send"]
            child_history = await gateway.page(child_id, compact=True)
            assert any(item.get("text") == "Subagent report" for item in child_history["items"])
            assert any(item.get("images") for item in source_items(child_history["items"]))
            usage = await gateway.grok.usage_for(session_id)
            assert (usage["kind"], usage["last"]["total_tokens"], usage["model_context_window"]) == ("grok_turn", 35, None)
            details = await gateway.details.get(session_id)
            assert details["current"]["mcp"]["items"][0]["name"] == "workspace_docs"
            assert details["recorded"]["settings"]["model_provider"] == "grok"
            assert details["recorded"]["settings"]["approval_policy"] == ("auto" if sandbox == "workspace-write" else "dontAsk")
        finally:
            await gateway.grok.close()
            await gateway.changes.close()
            await gateway.protocol.turns.close()
            gateway.db.close()

        resumed = Gateway(home, socket, data)
        resumed.rpc.connect = fail_codex
        try:
            await resumed.start_queued(queued)
            second = await resumed.protocol.dispatch("agents.wait", {"thread_id": session_id, "message_id": queued["id"], "timeout_seconds": 10})
            assert (second["status"], second["report"]) == ("completed", "Resumed native marker")
            assert second["turn_id"] != turn_id
            summary = await resumed.session(session_id)
            assert (summary["model"], summary["effort"]) == ("grok-alternate", "xhigh")
            assert summary["permission_mode"] == next_mode
            assert (await resumed.protocol.attach(session_id))["provider"] == "grok"
            history = await resumed.page(session_id, compact=True)
            assert [item["text"] for item in history["items"] if item.get("phase") == "final_answer"] == [
                "native marker", "Resumed native marker",
            ]
        finally:
            await resumed.grok.close()
            await resumed.changes.close()
            await resumed.protocol.turns.close()
            resumed.db.close()

    asyncio.run(test())
