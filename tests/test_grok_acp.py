import asyncio
import sys

import pytest

from codex_sessions.gateway import Gateway
from codex_sessions.grok import Grok


FIXTURE = '''
import json
import sys
import uuid

session = str(uuid.uuid4())
prompt = None
steers = []

def emit(**value):
    print(json.dumps({"jsonrpc": "2.0", **value}), flush=True)

for line in sys.stdin:
    message = json.loads(line)
    method, identity = message.get("method"), message.get("id")
    if method == "initialize":
        emit(id=identity, result={"protocolVersion": 1})
    elif method == "session/new":
        emit(id=identity, result={"sessionId": session})
    elif method == "session/prompt":
        assert message["params"]["sessionId"] == session
        prompt = identity
        emit(method="session/update", params={"sessionId": session, "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Working"}}})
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


@pytest.mark.skipif(sys.platform == "win32", reason="Grok workspace permissions require WSL or Unix")
def test_native_grok_default_steer_queue_and_promote_keep_the_original_turn(tmp_path, monkeypatch):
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

    async def check():
        gateway = Gateway(tmp_path / "home", tmp_path / "unused.sock", tmp_path / "data")
        dispatch = gateway.protocol.dispatch
        try:
            launched = await dispatch("agents.launch", {"provider": "grok", "cwd": str(root), "prompt": "Working",
                                                        "inherit_context": False})
            sid, turn = launched["thread_id"], launched["turn_id"]
            assert (await dispatch("agents.status", {"thread_id": sid}))["can_steer"]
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
        finally:
            await gateway.grok.close()
            await gateway.changes.close()
            await gateway.protocol.turns.close()
            gateway.db.close()

    asyncio.run(check())
