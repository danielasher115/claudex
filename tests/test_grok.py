import asyncio
import sys
import uuid

import pytest

from codex_sessions.grok import Grok
from codex_sessions.gateway import Gateway
from codex_sessions.mcp import TASKS, VERSION, Bridge


FIXTURE = '''
import json
import sys
import time
from pathlib import Path

args = sys.argv[1:]
cwd = Path(args[args.index("--cwd") + 1])
assert args[args.index("--permission-mode") + 1] == "dontAsk"
assert "MCPTool(claudex__*)" in args
prompt = Path(args[args.index("--prompt-file") + 1]).read_text(encoding="utf-8")
resume = "--resume" in args
session_id = args[args.index("--resume" if resume else "--session-id") + 1]

def emit(kind, **values):
    print(json.dumps({"type": kind, "session_id": session_id, **values}), flush=True)

emit("system", subtype="init", model="grok-native-fixture", skills=["workspace-review"],
     mcp_servers=[{"name": "workspace_docs", "status": "connected"}])

state = cwd / (session_id + ".session")
if resume:
    assert "Check the earlier file" in prompt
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
    emit("assistant", message={"stop_reason": "end_turn", "content": [{"type": "text", "text": marker}]})
    state.write_text(marker)
    emit("result", subtype="success", result=marker)
'''


def test_grok_stream_tools_mcp_queue_and_resume_after_gateway_restart(tmp_path, monkeypatch):
    program = tmp_path / "headless.py"
    program.write_text(FIXTURE, encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "example.txt").write_text("native marker", encoding="utf-8")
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
                "sandbox": "danger-full-access", "session_summary": "Keep the changes small",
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
            history = await gateway.page(session_id, compact=True)
            assert len([item for item in history["items"] if item.get("text") == "Reading the fixture"]) == 1
            tool = next(item for item in history["items"] if item.get("tool") == "read_file")
            assert tool["status"] == "completed" and tool["contentItems"][0]["text"] == "native marker"
            details = await gateway.details.get(session_id)
            assert details["current"]["mcp"]["items"][0]["name"] == "workspace_docs"
            assert details["recorded"]["settings"]["model_provider"] == "grok"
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
