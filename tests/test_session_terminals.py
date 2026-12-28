import asyncio
import shutil
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from codex_sessions.server import create_app
from test_smoke import Runtime, service
from test_thread_lifecycle import owned


def test_keep_retains_the_runtime_between_turns_even_when_no_shell_is_listed(tmp_path):
    async def check():
        gateway = service(tmp_path)
        owned(gateway)
        original = gateway.rpc.call
        releases = []
        shells = [{"processId": "running"}]

        async def call(method, params=None):
            if method == "thread/backgroundTerminals/list":
                return {"data": shells}
            if method == "thread/unsubscribe":
                releases.append(params["threadId"])
                return {"status": "unsubscribed"}
            return await original(method, params)

        gateway.rpc.call = call
        await gateway.background_shells.set_keep("a", True)
        await gateway.thread_lifecycle.reconcile()
        assert not releases
        shells.clear()
        await gateway.thread_lifecycle.reconcile()
        assert not releases
        gateway.rpc.sessions["a"] = "idle"
        await gateway.background_shells.set_keep("a", False)
        await gateway.thread_lifecycle.reconcile()
        assert releases == ["a"]
        gateway.db.close()

    asyncio.run(check())


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("tmux"), reason="Requires Linux tmux")
def test_terminal_survives_detach_and_cannot_be_attached_from_another_session_or_origin(tmp_path):
    app = create_app(tmp_path, tmp_path / "unused", tmp_path / "data")
    gateway = app.state.service
    gateway.rpc = Runtime()

    async def session(sid, **kwargs):
        return {"id": sid, "cwd": str(tmp_path)}

    gateway.session = session
    origin = "http://localhost:8766"
    url = "/api/sessions/a/terminals"
    with TestClient(app, base_url=origin, headers={"origin": origin}) as client:
        assert client.post(url, json={"action": "create"}, headers={"origin": "https://example.com"}).status_code == 403
        response = client.post(url, json={"action": "create", "command": "printf ready > started"})
        name = response.json()["id"]
        endpoint = f"ws://localhost:8766{url}/{name}"
        try:
            assert client.post(url, json={"action": "list"}).json()["terminals"][0]["id"] == name
            for path, source in ((endpoint, "https://example.com"), (endpoint.replace("/a/", "/b/"), origin)):
                with pytest.raises(WebSocketDisconnect):
                    with client.websocket_connect(path, headers={"origin": source}):
                        pytest.fail("Cross-session attachment accepted")
            for command, marker in ((b"export CHECK_STATE=456; echo $((CHECK_STATE+1))", b"457"),
                                    (b"echo $((CHECK_STATE+2))", b"458")):
                with client.websocket_connect(endpoint, headers={"origin": origin}) as socket:
                    socket.send_text("96x24")
                    socket.send_bytes(command + b"\r")
                    output = b""
                    while marker not in output:
                        output += socket.receive_bytes()
            assert Path(tmp_path, "started").read_text() == "ready"
        finally:
            assert client.post(url, json={"action": "close", "id": name}).json() == {"closed": True}
        assert client.post(url, json={"action": "list"}).json() == {"terminals": []}


@pytest.mark.skipif(sys.platform == "win32", reason="Requires Unix worker sandbox")
def test_grok_reuses_the_same_runtime_until_keep_alive_is_disabled(tmp_path, monkeypatch):
    from codex_sessions.grok import Grok
    from codex_sessions.gateway import Gateway
    from test_smoke import message

    program = tmp_path / "worker.py"
    program.write_text("""
import json, sys, uuid
counter = 0
for line in sys.stdin:
    frame = json.loads(line)
    data = {}
    if frame["method"] == "session/new":
        data["sessionId"] = str(uuid.uuid4())
    elif frame["method"] == "session/prompt":
        counter += 1
        update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": str(counter)}}
        print(json.dumps({"method": "session/update", "params": {"sessionId": frame["params"]["sessionId"], "update": update}}))
        data["stopReason"] = "end_turn"
    print(json.dumps({"id": frame["id"], "result": data}), flush=True)
""")
    monkeypatch.setattr(Grok, "executable", staticmethod(lambda: sys.executable))
    monkeypatch.setenv("GROK_HOME", str(tmp_path / "grok"))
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
            run = await dispatch("agents.launch", {"provider": "grok", "cwd": str(tmp_path), "prompt": "Work", "inherit_context": False})
            sid = run["thread_id"]
            await gateway.background_shells.set_keep(sid, True)
            first = gateway.grok.running[sid]
            await asyncio.wait_for(first.task, 10)
            assert first.process.returncode is None
            queued = await gateway.send(sid, message("Next"))
            await gateway.start_queued(queued)
            second = gateway.grok.running[sid]
            assert second.process.pid == first.process.pid
            await asyncio.wait_for(second.task, 10)
            assert (await dispatch("agents.result", {"thread_id": sid, "turn_id": second.id}))["report"] == "2"
            await gateway.background_shells.set_keep(sid, False)
            assert first.process.returncode is not None
        finally:
            await gateway.grok.close()
            await gateway.changes.close()
            await gateway.protocol.turns.close()
            gateway.db.close()

    asyncio.run(check())
