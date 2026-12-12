import httpx
import pytest

from codex_sessions import client


def setup_client(tmp_path, monkeypatch, send, ports):
    (tmp_path / "mcp.token").write_text("test-token", encoding="utf-8")
    http_client = httpx.Client
    runtimes = iter(ports)
    monkeypatch.setattr(client, "endpoint", lambda *_: (next(runtimes), "http://localhost"))
    monkeypatch.setattr(httpx, "Client", lambda **options: http_client(
        transport=httpx.MockTransport(send), **options))


def test_bridge_rediscovers_gateway_after_connection_refused(tmp_path, monkeypatch):
    requests = []

    def send(request):
        requests.append(request)
        if request.url.port == 49001:
            raise httpx.ConnectError("Connection refused", request=request)
        return httpx.Response(200, json={"result": {"thread_id": "accepted"}})

    setup_client(tmp_path, monkeypatch, send, [49001, 49002])
    result = client.call("agents.send", {"thread_id": "a", "text": "next", "mode": "queue"}, None, tmp_path)
    assert result == {"thread_id": "accepted"}
    assert [request.url.port for request in requests] == [49001, 49002]
    assert requests[0].content == requests[1].content


def test_bridge_does_not_retry_after_a_response_timeout(tmp_path, monkeypatch):
    requests = []

    def send(request):
        requests.append(request)
        raise httpx.ReadTimeout("No acknowledgement", request=request)

    setup_client(tmp_path, monkeypatch, send, [49001])
    with pytest.raises(httpx.ReadTimeout):
        client.call("agents.send", {"thread_id": "a", "text": "next", "mode": "queue"}, None, tmp_path)
    assert len(requests) == 1
