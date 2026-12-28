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


def test_keep_only_retains_loaded_workers_while_a_shell_exists(tmp_path):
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
        assert releases == ["a"]
        gateway.thread_lifecycle.acquired("a")
        shells.append({"processId": "next"})
        await gateway.background_shells.set_keep("a", False)
        await gateway.thread_lifecycle.reconcile()
        assert releases == ["a", "a"]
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
