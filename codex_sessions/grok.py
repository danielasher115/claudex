"""Run and resume native Grok CLI sessions using its own auth and on-disk history."""
import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
import sys
import tempfile
import time
import uuid
from pathlib import Path

from .grok_events import GrokEvents
from .platform import detached_process_options
from .rpc import RpcError

PREFIX = "grok:"
SANDBOXES = {"read-only": "read-only", "workspace-write": "workspace", "danger-full-access": "off"}
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")
BRIDGE_NAMES = ("claudex", "codex-session", "codex-sessions", "codex-mcp", "codex")


def owns(session_id):
    return isinstance(session_id, str) and session_id.startswith(PREFIX)


class Grok:
    owns = staticmethod(owns)

    def __init__(self, service, data_dir):
        self.service, self.db, self.data_dir = service, service.db, data_dir
        self.running = {}
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS grok_sessions (
                id TEXT PRIMARY KEY, native_id TEXT NOT NULL UNIQUE, updated_at REAL NOT NULL,
                model TEXT NOT NULL, effort TEXT, preview TEXT NOT NULL,
                initialized INTEGER NOT NULL DEFAULT 0, inventory TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS grok_turns (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, started_at REAL NOT NULL,
                completed_at REAL, status TEXT NOT NULL, error TEXT
            );
            CREATE INDEX IF NOT EXISTS grok_turns_session ON grok_turns(session_id, started_at);
            CREATE TABLE IF NOT EXISTS grok_items (
                session_id TEXT NOT NULL, turn_id TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(turn_id, id)
            );
            CREATE INDEX IF NOT EXISTS grok_items_session ON grok_items(session_id);
        """)
        self.db.execute("""
            UPDATE grok_turns SET status='interrupted', completed_at=?, error=?
            WHERE status='inProgress'
        """, (time.time(), "Claudex restarted while Grok was running."))
        self.db.commit()

    @staticmethod
    def executable():
        override = os.environ.get("CLAUDEX_GROK_BIN")
        if override:
            return shutil.which(os.path.expanduser(override))
        native = Path.home() / ".grok" / "bin" / ("grok.exe" if sys.platform == "win32" else "grok")
        return shutil.which("grok") or shutil.which(str(native))

    def catalog(self):
        return {"id": "grok", "name": "Grok", "available": bool(self.executable()),
                "default_model": "grok", "model_description": "Uses the default model from Grok CLI. An explicit native model ID is optional.",
                "can_steer": False}

    def validate(self, model, effort, sandbox):
        if not self.executable():
            raise ValueError("Install the Grok CLI and run grok login in the environment running Claudex.")
        if model and (not isinstance(model, str) or not MODEL_ID.fullmatch(model)):
            raise ValueError("Use grok or an exact Grok CLI model ID.")
        if effort and effort not in EFFORTS:
            raise ValueError("Choose a reasoning effort supported by your Grok CLI model.")
        if sys.platform == "win32" and sandbox != "danger-full-access":
            raise ValueError("Grok CLI filesystem sandbox profiles require WSL, Linux, or macOS. Launch from that environment or explicitly choose Full access.")

    def create(self, model, effort, prompt):
        native_id = str(uuid.uuid4())
        session_id = PREFIX + native_id
        self.db.execute("INSERT INTO grok_sessions(id,native_id,updated_at,model,effort,preview) VALUES (?,?,?,?,?,?)",
                        (session_id, native_id, time.time(), model, effort, prompt.replace("\n", " ")[:240]))
        return session_id

    def inventory(self, session_id):
        row = self.db.execute("SELECT inventory FROM grok_sessions WHERE id=?", (session_id,)).fetchone()
        return json.loads(row[0]) if row else {}

    def summaries(self, session_id=None):
        sql = """
            SELECT s.*, a.name, a.cwd, a.sandbox, a.created_at,
                   (SELECT status FROM grok_turns WHERE session_id=s.id ORDER BY started_at DESC LIMIT 1) AS turn_status
            FROM grok_sessions s JOIN agents a ON a.session_id=s.id
        """
        rows = self.db.execute(sql + (" WHERE s.id=?" if session_id else ""), (session_id,) if session_id else ())
        available = bool(self.executable())
        for row in rows:
            inventory = json.loads(row["inventory"])
            status = {"inProgress": "active", None: "failed"}.get(row["turn_status"], "saved" if row["initialized"] else "failed")
            failure = self.service.thread_lifecycle.failure(row["id"]) if status == "failed" else None
            if status == "failed" and not failure:
                previous = self.db.execute("SELECT error FROM grok_turns WHERE session_id=? ORDER BY started_at DESC LIMIT 1", (row["id"],)).fetchone()
                failure = previous[0] if previous else "Grok never started. Launch a new session after checking the CLI."
            yield {
                "id": row["id"], "title": row["name"], "preview": row["preview"],
                "cwd": row["cwd"], "sandbox": row["sandbox"], "model": inventory.get("model") or row["model"], "effort": row["effort"],
                "source": "claude", "origin": "grok", "provider": "grok", "status": status, "flags": [],
                "created_at": row["created_at"], "updated_at": row["updated_at"], "archived": False, "tokens": 0,
                "revision": f"grok:{row['updated_at']}:{self.service.revisions.get(row['id'], 0)}",
                "can_send": available and status != "failed", "can_steer": False, "can_steer_queued": False,
                "reason": failure or (None if available else "The Grok executable is unavailable."),
                "activity": self.service.activity.snapshot(row["id"], status, []),
            }

    def page(self, table, params):
        session_id = params["threadId"]
        filters, values = ["session_id=?"], [session_id]
        if table == "grok_items" and params.get("turnId"):
            filters.append("turn_id=?")
            values.append(params["turnId"])
        descending = params.get("sortDirection") == "desc" or table == "grok_turns"
        cursor = params.get("cursor")
        if cursor:
            if not isinstance(cursor, str) or not cursor.isdecimal():
                raise RpcError("Invalid Grok history cursor", -32602)
            filters.append("rowid < ?" if descending else "rowid > ?")
            values.append(int(cursor))
        limit = params.get("limit", 20)
        rows = list(self.db.execute(
            f"SELECT rowid,* FROM {table} WHERE {' AND '.join(filters)} ORDER BY rowid {'DESC' if descending else 'ASC'} LIMIT ?",
            (*values, limit + 1),
        ))
        return rows[:limit], str(rows[limit - 1]["rowid"]) if len(rows) > limit else None

    def turn(self, row, full):
        result = {"id": row["id"], "status": row["status"], "startedAt": row["started_at"],
                  "completedAt": row["completed_at"], "error": {"message": row["error"]} if row["error"] else None}
        if full:
            result["items"] = [json.loads(value[0]) for value in self.db.execute(
                "SELECT payload FROM grok_items WHERE turn_id=? ORDER BY rowid", (row["id"],))]
        return result

    async def call(self, method, params):
        session_id = params["threadId"]
        if method == "turn/start":
            return await self.start(session_id, params["input"])
        if method == "turn/interrupt":
            active = self.running.get(session_id)
            if active and active[0] == params["turnId"]:
                active[2].set()
                await self.terminate(active[1])
            return {}
        if method == "thread/read":
            summary = next(self.summaries(session_id), None)
            if not summary:
                raise RpcError("Grok session not found", -32602)
            return {"thread": {"id": session_id, "model": summary["model"], "cwd": summary["cwd"],
                               "source": "grok", "modelProvider": "grok", "status": {"type": summary["status"]}}}
        if method == "thread/turns/list":
            rows, cursor = self.page("grok_turns", params)
            return {"data": [self.turn(row, params.get("itemsView") == "full") for row in rows], "nextCursor": cursor}
        if method == "thread/items/list":
            rows, cursor = self.page("grok_items", params)
            return {"data": [{"turnId": row["turn_id"], "item": json.loads(row["payload"])} for row in rows], "nextCursor": cursor}
        raise RpcError("This operation is unavailable through the Grok CLI.", -32601)

    async def start(self, session_id, inputs):
        if session_id in self.running:
            raise RpcError("This Grok session already has an active turn.", -32602)
        row = self.db.execute("SELECT * FROM grok_sessions WHERE id=?", (session_id,)).fetchone()
        agent = self.service.protocol.agent(session_id)
        if not row or not agent:
            raise RpcError("Grok session not found", -32602)
        request = json.loads(agent["request_json"])
        executable = self.executable()
        if not executable:
            raise RpcError("The Grok CLI executable is unavailable.", -32602)
        model, effort = request["model"], request.get("effort")
        sandbox = SANDBOXES[agent["sandbox"]]
        args = ["--cwd", agent["cwd"], "--resume" if row["initialized"] else "--session-id", row["native_id"],
                "--output-format", "streaming-messages-json", "--include-partial-messages",
                "--permission-mode", "dontAsk", "--sandbox", sandbox]
        if sandbox == "read-only":
            args.extend(("--tools", "read_file,grep,list_dir,glob", "--deny", "MCPTool(*)"))
        else:
            for name in BRIDGE_NAMES:
                args.extend(("--deny", f"MCPTool({name}__*)"))
        if model != "grok":
            args.extend(("--model", model))
        if effort:
            args.extend(("--reasoning-effort", effort))
        prompt = "\n\n".join(item.get("text", "") if item["type"] == "text" else
                             f"Attached image: {item['path']}\nRead this local image with your native file/image reader."
                             for item in inputs if item.get("type") in ("text", "localImage"))
        turn_id, now = str(uuid.uuid4()), time.time()
        with tempfile.NamedTemporaryFile(mode="w", prefix="grok-prompt-", dir=self.data_dir, encoding="utf-8", delete=False) as stream:
            path = Path(stream.name)
            stream.write(prompt)
        try:
            process = await asyncio.create_subprocess_exec(
                executable, *args, "--prompt-file", str(path), cwd=agent["cwd"], stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=64 * 1024 * 1024,
                env={**os.environ, "GROK_DISABLE_AUTOUPDATER": "1"}, **detached_process_options())
        except (OSError, asyncio.CancelledError) as exc:
            path.unlink(missing_ok=True)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise RpcError("Could not start the Grok CLI. Check the executable and workspace.", -32602) from exc
        events = GrokEvents(inputs[0]["text"])
        self.db.execute("INSERT INTO grok_turns VALUES (?,?,?,NULL,'inProgress',NULL)", (turn_id, session_id, now))
        self.db.execute("UPDATE grok_sessions SET updated_at=? WHERE id=?", (now, session_id))
        self.persist(session_id, turn_id, events)
        turn = {"id": turn_id, "status": "inProgress", "startedAt": now}
        activity = self.service.activity.state(session_id, turn_id)
        activity["turn_started_at"] = now
        self.service.activity.update(activity, {"phase": "working", "label": "Starting turn", "detail": "Grok CLI started"})
        stopped = asyncio.Event()
        task = asyncio.create_task(self.consume(session_id, row["native_id"], turn, process, events, path, stopped))
        self.running[session_id] = (turn_id, process, stopped, task)
        return {"turn": turn}

    def persist(self, session_id, turn_id, events):
        if events.dirty:
            self.db.executemany(
                "INSERT INTO grok_items VALUES (?,?,?,?) ON CONFLICT(turn_id,id) DO UPDATE SET payload=excluded.payload",
                [(session_id, turn_id, identity, json.dumps(events.items[identity], ensure_ascii=False))
                 for identity in events.dirty],
            )
            events.dirty.clear()
        if events.initialized:
            self.db.execute("UPDATE grok_sessions SET initialized=1, inventory=? WHERE id=?",
                            (json.dumps(events.inventory, ensure_ascii=False), session_id))
        self.db.commit()
        self.service.changed(session_id)

    async def consume(self, session_id, native_id, turn, process, events, path, stopped):
        turn_id = turn["id"]
        error = None
        read = None
        published = time.monotonic()
        try:
            while True:
                read = read or asyncio.create_task(process.stdout.readline())
                done, _ = await asyncio.wait((read,), timeout=0.3 if events.dirty else None)
                if done:
                    line = read.result()
                    read = None
                    if not line:
                        break
                    try:
                        event = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(event, dict):
                        events.feed(event, native_id)
                        if events.session_mismatch:
                            error = "Grok returned another session ID. The response was not attached."
                            await self.terminate(process)
                            break
                        if events.initialized:
                            path.unlink(missing_ok=True)
                if events.dirty and time.monotonic() - published >= .25:
                    self.persist(session_id, turn_id, events)
                    self.service.activity.hydrate(session_id, {**turn, "items": list(events.items.values())})
                    published = time.monotonic()
            code = await asyncio.wait_for(process.wait(), timeout=15)
            result = events.result or {}
            if not error and (code or not events.result or result.get("is_error")):
                errors = result.get("errors") or []
                native_error = errors[0] if errors and isinstance(errors[0], str) else ""
                if any(word in native_error.lower() for word in ("sign in", "signed in", "authenticated", "unauthorized")):
                    error = "Run grok login in the environment running Claudex, then launch again."
                else:
                    error = ("Grok CLI ended without completing the turn. Check grok whoami, the workspace sandbox, and Grok CLI logs."
                             if not native_error else "Grok CLI reported an execution error. Check the Grok CLI logs for details.")
        except (Exception, asyncio.CancelledError):
            await self.terminate(process)
            error = "Claudex could not read the Grok CLI stream."
        finally:
            if read:
                read.cancel()
                await asyncio.gather(read, return_exceptions=True)
            path.unlink(missing_ok=True)
            status = "interrupted" if stopped.is_set() else "failed" if error else "completed"
            events.finish(status)
            now = time.time()
            self.db.execute("UPDATE grok_turns SET status=?,completed_at=?,error=? WHERE id=?",
                            (status, now, error if status == "failed" else None, turn_id))
            self.db.execute("UPDATE grok_sessions SET updated_at=? WHERE id=?", (now, session_id))
            if not events.initialized and not self.db.execute("SELECT initialized FROM grok_sessions WHERE id=?", (session_id,)).fetchone()[0]:
                self.db.execute("UPDATE messages SET status='failed',error=? WHERE session_id=? AND status='queued'",
                                (error or "The original Grok session never started.", session_id))
            self.persist(session_id, turn_id, events)
            self.running.pop(session_id, None)
            completed = {"method": "turn/completed", "params": {"threadId": session_id,
                         "turn": {**turn, "status": status, "completedAt": now}}}
            self.service.activity.observe(completed)
            self.service.protocol.turns.observe(completed)

    @staticmethod
    async def terminate(process):
        if process.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
        try:
            await asyncio.wait_for(process.wait(), 12)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            await process.wait()

    async def close(self):
        running = list(self.running.values())
        for _, _, stopped, _ in running:
            stopped.set()
        await asyncio.gather(*(self.terminate(process) for _, process, _, _ in running))
        await asyncio.gather(*(task for _, _, _, task in running))
