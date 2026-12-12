"""Stream a session catalog baseline, then updates keyed by session ID."""
import asyncio
import json
import time

POLL_SECONDS = 2
HEARTBEAT_SECONDS = 15


async def session_events(sessions, disconnected):
    previous = None
    previous_rows = {}
    sent_at = time.monotonic()
    while not await disconnected():
        snapshot = await sessions()
        frame = None
        if snapshot is not previous:
            rows = {session["id"]: session for session in snapshot["sessions"]}
            if previous is None:
                frame = f"data: {json.dumps(snapshot, separators=(',', ':'))}\n\n"
            else:
                changes = {}
                changed = [row for session_id, row in rows.items() if row != previous_rows.get(session_id)]
                removed = [session_id for session_id in previous_rows if session_id not in rows]
                if changed:
                    changes["changed"] = changed
                if removed:
                    changes["removed"] = removed
                if snapshot["connection"] != previous["connection"]:
                    changes["connection"] = snapshot["connection"]
                if changes:
                    frame = f"event: sessions-changed\ndata: {json.dumps(changes, separators=(',', ':'))}\n\n"
            previous, previous_rows = snapshot, rows

        now = time.monotonic()
        if frame:
            yield frame
            sent_at = now
        elif now - sent_at >= HEARTBEAT_SECONDS:
            yield ": heartbeat\n\n"
            sent_at = now
        await asyncio.sleep(POLL_SECONDS)
