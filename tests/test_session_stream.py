import asyncio
import json

from codex_sessions import session_stream


def read_data(frame):
    return json.loads(next(line[6:] for line in frame.splitlines() if line.startswith("data: ")))


def test_live_stream_only_sends_changed_rows_and_recovers_from_a_fresh_baseline(monkeypatch):
    monkeypatch.setattr(session_stream, "POLL_SECONDS", 0)
    archived = [{"id": f"archive-{index}", "status": "saved", "preview": "Earlier work" * 60} for index in range(1300)]
    busy = {"id": "busy", "status": "active", "activity": {"detail": "Reading files"}}
    retired = {"id": "retired", "status": "saved"}
    connected = {"connected": True, "error": None}
    baseline = {"sessions": [busy, retired, *archived], "connection": connected}
    updated = {**busy, "activity": {"detail": "Running tests"}}
    added = {"id": "new", "status": "active"}
    changed = {"sessions": [added, *archived, updated], "connection": connected}
    disconnected = {"connected": False, "error": "Offline"}
    final = {**changed, "connection": disconnected}

    async def check(snapshots):
        pending = iter(snapshots)
        remaining = len(snapshots)

        async def read_snapshot():
            nonlocal remaining
            remaining -= 1
            return next(pending)

        async def connection_closed():
            return remaining == 0

        return [frame async for frame in session_stream.session_events(read_snapshot, connection_closed)]

    full, delta, connection = asyncio.run(check([baseline, {**baseline, "sessions": list(reversed(baseline["sessions"]))}, changed, final]))
    assert read_data(full) == baseline
    assert delta.startswith("event: sessions-changed\n")
    assert read_data(delta) == {"changed": [added, updated], "removed": ["retired"]}
    assert len(full) > 1_000_000 and len(delta) < 250
    assert read_data(connection) == {"connection": disconnected}
    reconnect, = asyncio.run(check([final]))
    assert reconnect.startswith("data: ")
    assert read_data(reconnect) == final
