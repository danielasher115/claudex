import json
import os
import sqlite3
import re
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from threading import Lock


ROLLOUT_INDEX_FILES = 8
ROLLOUT_INDEX_CHECKPOINTS = 2048
ROLLOUT_INDEX_STRIDE = 40
HISTORY_ITEMS = {"response_item", "compacted"}
EXTERNAL_STATUS_CACHE_FILES = 256


@dataclass
class RolloutIndex:
    signature: tuple[int, int, int]
    offset: int = 0
    count: int = 0
    stride: int = ROLLOUT_INDEX_STRIDE
    checkpoints: tuple[int, ...] = ()


class History:
    def __init__(self, home: Path):
        self.home = home
        self.indexes = OrderedDict()
        self.index_lock = Lock()
        self.external_states = OrderedDict()

    def sessions(self):
        candidates = [path for directory in (self.home, self.home / "sqlite") for path in directory.glob("state_*.sqlite") if re.fullmatch(r"state_\d+\.sqlite", path.name)]
        if not candidates:
            return []
        db = max(candidates, key=lambda path: (int(path.stem.split("_")[1]), path.parent == self.home / "sqlite"))
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute("SELECT * FROM threads ORDER BY updated_at DESC")]
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='thread_spawn_edges'").fetchone():
                parents = dict(conn.execute("SELECT child_thread_id,parent_thread_id FROM thread_spawn_edges"))
                for row in rows:
                    if row["id"] in parents:
                        row["native_parent_id"] = parents[row["id"]]
            return rows

    def find(self, session_id):
        row = next((s for s in self.sessions() if s["id"] == session_id), None)
        if row is None:
            raise KeyError("Session not found")
        return row

    def rollout(self, row):
        path = Path(row.get("rollout_path") or "").resolve()
        if any(path.is_relative_to((self.home / directory).resolve()) for directory in ("sessions", "archived_sessions")) and path.is_file():
            return path
        return None

    @staticmethod
    def read_records(stream):
        position = stream.tell()
        while line := stream.readline():
            if not line.endswith(b"\n"):
                stream.seek(position)
                break
            offset = position
            position += len(line)
            try:
                record = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(record, dict):
                yield offset, record

    def iter_records(self, row):
        if (path := self.rollout(row)) is not None:
            with path.open("rb") as stream:
                for _, record in self.read_records(stream):
                    yield record

    def _index(self, path, stream):
        stat = os.fstat(stream.fileno())
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        with self.index_lock:
            previous = self.indexes.get(path)
            if previous:
                self.indexes.move_to_end(path)
                if previous.signature == signature:
                    return previous
        append = previous and previous.signature[0] == stat.st_ino and stat.st_size > previous.signature[2]
        index = RolloutIndex(signature)
        if append:
            index.offset, index.count, index.stride = previous.offset, previous.count, previous.stride
        checkpoints = list(previous.checkpoints) if append else []
        stream.seek(index.offset)
        for offset, record in self.read_records(stream):
            if record.get("type") not in HISTORY_ITEMS:
                continue
            if index.count % index.stride == 0:
                checkpoints.append(offset)
                if len(checkpoints) > ROLLOUT_INDEX_CHECKPOINTS:
                    checkpoints = checkpoints[::2]
                    index.stride *= 2
            index.count += 1
        index.offset = stream.tell()
        index.checkpoints = tuple(checkpoints)
        with self.index_lock:
            self.indexes[path] = index
            self.indexes.move_to_end(path)
            if len(self.indexes) > ROLLOUT_INDEX_FILES:
                self.indexes.popitem(last=False)
        return index

    def revision(self, row):
        if row.get("history_mode") == "paginated":
            return f"paginated:{row.get('updated_at_ms', row.get('updated_at', ''))}"
        path = Path(row.get("rollout_path") or "")
        try:
            stat = path.stat()
            return f"{stat.st_mtime_ns}:{stat.st_size}"
        except OSError:
            return "missing"

    def external_busy(self, row):
        path = self.rollout(row)
        if path is None:
            return False
        stat = path.stat()
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        cached = self.external_states.get(path)
        if cached:
            self.external_states.move_to_end(path)
            if cached[0] == signature:
                return cached[1]
        append = cached and cached[0][0] == stat.st_ino and stat.st_size > cached[0][2]
        active = cached[1] if append else False
        with path.open("rb") as stream:
            if append:
                stream.seek(cached[2])
            for _, record in self.read_records(stream):
                if record.get("type") != "event_msg":
                    continue
                kind = record.get("payload", {}).get("type")
                if kind in ("task_started", "turn_started"):
                    active = True
                elif kind in ("task_complete", "turn_complete", "turn_aborted"):
                    active = False
            offset = stream.tell()
        self.external_states[path] = (signature, active, offset)
        if len(self.external_states) > EXTERNAL_STATUS_CACHE_FILES:
            self.external_states.popitem(last=False)
        return active

    def page(self, row, before=None, limit=40):
        if row.get("history_mode") == "paginated":
            raise ValueError("Connect to the Codex daemon to read this session's paginated history.")
        start = 0
        entries = []
        if (path := self.rollout(row)) is not None:
            with path.open("rb") as stream:
                index = self._index(path, stream)
                end = min(max(0, int(before)), index.count) if before is not None else index.count
                start = max(0, end - limit)
                if start < end:
                    checkpoint = start // index.stride
                    first = checkpoint * index.stride
                    stream.seek(index.checkpoints[checkpoint])
                    records = (record for _, record in self.read_records(stream) if record.get("type") in HISTORY_ITEMS)
                    entries = list(enumerate(islice(records, start - first, end - first), start))
        items = []
        for i, record in entries:
            payload = record.get("payload", {})
            if payload.get("role") in ("developer", "system"):
                continue
            items.append({"id": f"record-{i}", "type": "record", "record": payload, "timestamp": record.get("timestamp")})
        return {"items": items, "next_cursor": str(start) if start else None, "source": "recorded", "warning": None}
