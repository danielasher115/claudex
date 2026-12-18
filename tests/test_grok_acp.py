import asyncio
import sys

import pytest

from codex_sessions.gateway import Gateway
from codex_sessions.grok import Grok
from codex_sessions.mcp_tasks import Tasks
from codex_sessions import grok_permissions


FIXTURE = '''
import json
import sys
import uuid

session = str(uuid.uuid4())
prompt = None
prompt_text = ""
steers = []
dismissed = False

def emit(**value):
    print(json.dumps({"jsonrpc": "2.0", **value}), flush=True)

for line in sys.stdin:
    message = json.loads(line)
    method, identity = message.get("method"), message.get("id")
    if method == "initialize":
        assert message["params"]["_meta"]["startupHints"]["nonInteractive"] is False
        emit(id=identity, result={"protocolVersion": 1})
    elif method == "session/new":
        emit(id=identity, result={"sessionId": session})
    elif method == "session/prompt":
        assert message["params"]["sessionId"] == session
        prompt_text = message["params"]["prompt"][0]["text"]
        if prompt is not None:
            assert "Do not retry that action" in prompt_text
            prompt = identity
            if dismissed:
                emit(method="session/update", params={"sessionId": session, "update": {
                    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Recovered"}}})
                emit(id=prompt, result={"stopReason": "end_turn"})
            continue
        prompt = identity
        if prompt_text.startswith("Ask early"):
            emit(id="approval", method="session/request_permission", params={"sessionId": session,
                 "toolCall": {"toolCallId": "early", "name": "web_fetch", "title": "Fetch a page"}, "options": [
                     {"optionId": "allow", "kind": "allow_once"},
                     {"optionId": "one-time-no", "kind": "reject_once"},
                 ]})
            continue
        if prompt_text.startswith("Native dismissal"):
            dismissed = True
            emit(method="session/update", params={"sessionId": session, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "native-mcp", "title": "use_tool", "status": "in_progress"}})
            emit(method="session/update", params={"sessionId": session, "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "native-mcp", "status": "failed",
                "rawOutput": "User rejected MCP: github-get_file_contents - No one can approve this action in a non-interactive session."}})
            emit(id=prompt, result={"stopReason": "cancelled"})
            continue
        emit(method="session/update", params={"sessionId": session, "update": {
            "sessionUpdate": "tool_call", "toolCallId": "blocked_tool", "title": "Read a page", "kind": "fetch",
            "rawInput": {"url": "https://example.test/guide"}, "status": "pending"}})
        emit(id="approval", method="session/request_permission", params={"sessionId": session,
             "toolCall": {"toolCallId": "blocked_tool", "name": "web_fetch"}, "options": [
                 {"optionId": "allow", "kind": "allow_once"},
                 {"optionId": "permanent-no", "kind": "reject_always"},
                 {"optionId": "one-time-no", "kind": "reject_once"},
             ]})
    elif identity == "approval":
        outcome = message["result"]["outcome"]
        if outcome == {"outcome": "selected", "optionId": "allow"}:
            emit(method="session/update", params={"sessionId": session, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Approved and ran"}}})
            emit(id=prompt, result={"stopReason": "end_turn"})
        else:
            assert outcome == {"outcome": "selected", "optionId": "one-time-no"}
            if prompt_text.startswith("Working"):
                continue
            dismissed = True
            emit(id=prompt, result={"stopReason": "cancelled"})
    elif method == "_x.ai/interject":
        data = message["params"]
        assert data["sessionId"] == session and prompt is not None
        steers.append(data["text"])
        emit(id=identity, result={"result": {"status": "queued"}})
        emit(method="_x.ai/session/interjection", params={"sessionId": session,
             "interjectionId": data["interjectionId"], "text": data["text"]})
        if len(steers) == 2:
            emit(method="session/update", params={"sessionId": session, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": " and ".join(steers)}}})
            emit(id=prompt, result={"stopReason": "end_turn"})
'''


@pytest.fixture
def acp_fixture(tmp_path, monkeypatch):
    program = tmp_path / "acp_fixture.py"
    program.write_text(FIXTURE)
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setattr(Grok, "executable", staticmethod(lambda: sys.executable))
    spawn = asyncio.create_subprocess_exec

    async def subprocess(executable, *args, **options):
        if args[-1:] == ("stdio",):
            return await spawn(executable, str(program), *args, **options)
        return await spawn(executable, *args, **options)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", subprocess)
    return root


@pytest.mark.skipif(sys.platform == "win32", reason="Grok workspace permissions require WSL or Unix")
def test_native_grok_default_steer_queue_and_promote_keep_the_original_turn(tmp_path, acp_fixture):
    root = acp_fixture

    async def check():
        gateway = Gateway(tmp_path / "home", tmp_path / "unused.sock", tmp_path / "data")
        dispatch = gateway.protocol.dispatch
        try:
            launched = await dispatch("agents.launch", {"provider": "grok", "cwd": str(root), "prompt": "Working",
                                                        "inherit_context": False})
            sid, turn = launched["thread_id"], launched["turn_id"]
            assert (await dispatch("agents.status", {"thread_id": sid}))["can_steer"]
            assert gateway.grok.catalog()["can_steer"]
            saved = await dispatch("agents.set_model", {"thread_id": sid, "relay_permissions": True})
            assert saved["applies_to"] == "next_turn"
            settings = await dispatch("agents.status", {"thread_id": sid})
            assert settings["relay_permissions"] is False and settings["next_relay_permissions"] is True
            task_id = f"c1:r:{sid}:{turn}:1000"
            async with asyncio.timeout(5):
                while True:
                    active = await Tasks(dispatch).get(task_id)
                    if "web_fetch" in active["statusMessage"]:
                        break
                    await asyncio.sleep(.05)
            assert active["status"] == "working"
            immediate = await dispatch("agents.send", {"thread_id": sid, "text": "first steer"})
            queued = await dispatch("agents.send", {"thread_id": sid, "text": "second steer", "mode": "queue"})
            assert (immediate["mode"], immediate["status"], immediate["turn_id"]) == ("steer", "delivered", turn)
            assert (queued["mode"], queued["status"], queued["turn_id"]) == ("queue", "queued", None)
            promoted = await dispatch("agents.steer", {"thread_id": sid, "message_id": queued["message_id"],
                                                     "expected_turn_id": turn})
            assert (promoted["id"], promoted["mode"], promoted["status"], promoted["turn_id"]) == (
                queued["id"], "steer", "delivered", turn,
            )
            report = await dispatch("agents.wait", {"thread_id": sid, "turn_id": turn, "timeout_seconds": 10})
            assert (report["status"], report["report"]) == ("completed", "first steer and second steer")
            assert (report["permission_notice"]["tool"], report["permission_notice"]["state"]) == ("web_fetch", "refused")
        finally:
            await gateway.grok.close()
            await gateway.changes.close()
            await gateway.protocol.turns.close()
            gateway.db.close()

    asyncio.run(check())


@pytest.mark.skipif(sys.platform == "win32", reason="Grok workspace permissions require WSL or Unix")
@pytest.mark.parametrize("decision,expected", [
    ("allow_once", "Approved and ran"), ("reject_once", "Recovered"), (None, "Recovered"),
])
def test_parent_can_answer_exact_live_grok_permission_or_let_it_expire(tmp_path, acp_fixture, monkeypatch, decision, expected):
    if decision is None:
        monkeypatch.setattr(grok_permissions, "TIMEOUT", 1.2)

    async def check():
        gateway = Gateway(tmp_path / "home", tmp_path / "unused.sock", tmp_path / "data")
        dispatch = gateway.protocol.dispatch
        try:
            run = await dispatch("agents.launch", {"provider": "grok", "cwd": str(acp_fixture), "prompt": "Work",
                                                   "inherit_context": False, "relay_permissions": True})
            sid, turn = run["thread_id"], run["turn_id"]
            target = {"thread_id": sid, "turn_id": turn}
            waiting = await dispatch("agents.wait", {**target, "timeout_seconds": 5, "fields": ["permission_requests"]})
            assert waiting["status"] == "waiting_on_approval"
            approval, = waiting["permission_requests"]
            assert approval["action"]["rawInput"] == {"url": "https://example.test/guide"}
            assert approval["choices"] == ["allow_once", "reject_once"]
            task = await Tasks(dispatch).get(f"c1:r:{sid}:{turn}:1000")
            assert task["status"] == "working"
            assert task["_meta"]["codexSessions"]["permissionRequestIds"] == [approval["request_id"]]
            response = {**target, "request_id": approval["request_id"], "decision": decision or "allow_once"}
            with pytest.raises(ValueError, match="live approval channel"):
                await dispatch("agents.respond_permission", {**response, "turn_id": "wrong"})
            with pytest.raises(ValueError, match="No pending"):
                await dispatch("agents.respond_permission", {**response, "request_id": "wrong"})
            with pytest.raises(ValueError, match="options offered"):
                await dispatch("agents.respond_permission", {**response, "decision": "allow_always"})
            if decision:
                assert (await dispatch("agents.respond_permission", response))["status"] == "accepted"
                with pytest.raises(ValueError, match="No pending|no live"):
                    await dispatch("agents.respond_permission", response)
            if decision is None:
                await asyncio.sleep(1.3)
            async with asyncio.timeout(6):
                while True:
                    result = await dispatch("agents.wait", {**target, "timeout_seconds": 1})
                    if result["status"] == "completed":
                        break
                    await asyncio.sleep(.05)
            assert result["report"] == expected
            assert "permission_requests" not in await dispatch("agents.status", {"thread_id": sid})
        finally:
            await gateway.grok.close()
            await gateway.changes.close()
            await gateway.protocol.turns.close()
            gateway.db.close()

    asyncio.run(check())


@pytest.mark.skipif(sys.platform == "win32", reason="Grok workspace permissions require WSL or Unix")
def test_grok_continues_after_native_dismissal_without_an_acp_permission_request(tmp_path, acp_fixture):
    async def check():
        gateway = Gateway(tmp_path / "home", tmp_path / "unused.sock", tmp_path / "data")
        dispatch = gateway.protocol.dispatch
        try:
            run = await dispatch("agents.launch", {"provider": "grok", "cwd": str(acp_fixture), "prompt": "Native dismissal",
                                                   "inherit_context": False, "relay_permissions": True})
            result = await dispatch("agents.wait", {"thread_id": run["thread_id"], "turn_id": run["turn_id"], "timeout_seconds": 5})
            assert result["status"] == "completed"
            assert result["report"] == "Recovered"
            assert result["permission_notice"]["tool"] == "github-get_file_contents"
        finally:
            await gateway.grok.close()
            await gateway.changes.close()
            await gateway.protocol.turns.close()
            gateway.db.close()
    asyncio.run(check())


@pytest.mark.skipif(sys.platform == "win32", reason="Grok workspace permissions require WSL or Unix")
def test_permission_relay_accepts_a_request_that_arrives_before_the_tool_input(tmp_path, acp_fixture):
    async def check():
        gateway = Gateway(tmp_path / "home", tmp_path / "unused.sock", tmp_path / "data")
        dispatch = gateway.protocol.dispatch
        try:
            run = await dispatch("agents.launch", {"provider": "grok", "cwd": str(acp_fixture), "prompt": "Ask early",
                                                   "inherit_context": False, "relay_permissions": True})
            target = {"thread_id": run["thread_id"], "turn_id": run["turn_id"]}
            waiting = await dispatch("agents.wait", {**target, "timeout_seconds": 5, "fields": ["permission_requests"]})
            assert waiting["status"] == "waiting_on_approval"
            approval, = waiting["permission_requests"]
            assert approval["action"]["name"] == "web_fetch"
            assert "rawInput" not in approval["action"]
            await dispatch("agents.respond_permission", {**target, "request_id": approval["request_id"], "decision": "allow_once"})
            result = await dispatch("agents.wait", {**target, "timeout_seconds": 5})
            assert (result["status"], result["report"]) == ("completed", "Approved and ran")
        finally:
            await gateway.grok.close()
            await gateway.changes.close()
            await gateway.protocol.turns.close()
            gateway.db.close()

    asyncio.run(check())
