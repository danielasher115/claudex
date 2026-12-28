"""Run and resume native Grok CLI sessions using its own auth and on-disk history."""
import asyncio
import base64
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
from functools import lru_cache
from typing import NamedTuple

from .context_usage import snapshot

from .grok_acp import GrokAcp
from .grok_changes import project_edit
from .grok_events import GrokEvents, blocked_permission
from .grok_sources import companions, evidence
from .launch_selection import selected
from .platform import detached_process_options, quiet_process_options
from .rpc import RpcError

PREFIX = "grok:"
SANDBOXES = {"read-only": "read-only", "workspace-write": "workspace", "danger-full-access": "off"}
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")
DEFAULT_PERMISSION_MODE = "dontAsk"
GROK_PERMISSION_MODES = (DEFAULT_PERMISSION_MODE, "auto")
BRIDGE_NAMES = ("claudex", "codex-session", "codex-sessions", "codex-mcp", "codex")


def owns(session_id):
    return isinstance(session_id, str) and session_id.startswith(PREFIX)


def configured_permission_mode(request):
    return request.get("next_permission_mode", request.get("permission_mode", DEFAULT_PERMISSION_MODE))



IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}


def grok_prompt(inputs):
    return "\n\n".join(item.get("text", "") if item["type"] == "text" else
                       f"Attached image: {item['path']}\nRead this local image with your native file/image reader."
                       for item in inputs if item.get("type") in ("text", "localImage"))


def prompt_blocks(inputs):
    text = grok_prompt(inputs)
    blocks = [{"type": "text", "text": text}] if text else []
    for item in inputs:
        if item.get("type") != "localImage" or not isinstance(item.get("path"), str):
            continue
        path = Path(item["path"])
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if not data or len(data) > 25 * 1024 * 1024:
            continue
        blocks.append({"type": "image", "mimeType": IMAGE_TYPES.get(path.suffix.lower(), "application/octet-stream"),
                       "data": base64.b64encode(data).decode("ascii")})
    return blocks or [{"type": "text", "text": ""}]


def plugin_directories(request):
    """Install paths of caller plugins Grok should load for this launch."""
    choice = (request.get("inherit") or {}).get("plugins", True)
    if choice is False:
        return []
    found = []
    for item in (request.get("context") or {}).get("plugin_dirs") or []:
        if not isinstance(item, dict):
            continue
        path, name = item.get("path"), item.get("name")
        if choice is not True and not selected(choice, name if isinstance(name, str) else ""):
            continue
        if not isinstance(path, str) or "\x00" in path:
            continue
        candidate = Path(path)
        if not candidate.is_absolute() or not candidate.is_dir():
            continue
        try:
            resolved = str(candidate.resolve())
        except OSError:
            continue
        if resolved not in found:
            found.append(resolved)
        if len(found) == 32:
            break
    return found

def _text(value, limit=280):
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text[:limit] if text else None


def _source(value):
    return value if isinstance(value, dict) else {}


def _compact(record):
    return {key: value for key, value in record.items() if value is not None}


def project_runtime(payload, *, session_plugins=(), mcp_denied=()):
    """Compact the Grok inspect report into the fields the context panel reads."""
    if not isinstance(payload, dict):
        raise ValueError("Grok inspect did not return an inventory")
    denied = {name for name in mcp_denied if isinstance(name, str)}
    deny_all = "*" in denied
    servers, plugins, skills, agents = [], [], [], []
    seen = set()
    for server in payload.get("mcpServers") or []:
        if not isinstance(server, dict) or not isinstance(server.get("name"), str) or len(servers) == 64:
            continue
        name = server["name"]
        blocked = deny_all or name in denied
        source = _source(server.get("source"))
        servers.append(_compact({
            "name": name, "status": "denied" if blocked else server.get("transport") or "configured",
            "enabled": not blocked, "transport": server.get("transport"), "source": source.get("type"), "tools": [],
        }))
    for plugin in payload.get("plugins") or []:
        if not isinstance(plugin, dict) or not isinstance(plugin.get("name"), str) or len(plugins) == 64:
            continue
        provides = plugin.get("provides") if isinstance(plugin.get("provides"), dict) else {}
        plugins.append(_compact({
            "name": plugin["name"], "enabled": bool(plugin.get("enabled")), "scope": plugin.get("scope"),
            "path": plugin.get("path") if isinstance(plugin.get("path"), str) else None,
            "trusted": plugin.get("trusted") if isinstance(plugin.get("trusted"), bool) else None,
            "skills": provides.get("skills") if isinstance(provides.get("skills"), int) else None,
            "agents": provides.get("agents") if isinstance(provides.get("agents"), int) else None,
        }))
        seen.add(plugin["name"])
    for plugin in session_plugins:
        if not isinstance(plugin, dict) or not isinstance(plugin.get("name"), str) or plugin["name"] in seen or len(plugins) == 64:
            continue
        plugins.append(_compact({"name": plugin["name"], "enabled": True, "scope": "session",
                                 "path": plugin.get("path") if isinstance(plugin.get("path"), str) else None}))
        seen.add(plugin["name"])
    for skill in payload.get("skills") or []:
        if not isinstance(skill, dict) or not isinstance(skill.get("name"), str) or len(skills) == 200:
            continue
        source = _source(skill.get("source"))
        skills.append(_compact({
            "name": skill["name"], "description": _text(skill.get("description")), "scope": source.get("type"),
            "path": source.get("path") if isinstance(source.get("path"), str) else None,
            "enabled": skill.get("userInvocable", True) is not False,
        }))
    for agent in payload.get("agents") or []:
        if not isinstance(agent, dict) or not isinstance(agent.get("name"), str) or len(agents) == 32:
            continue
        source = _source(agent.get("source"))
        agents.append(_compact({"name": agent["name"], "description": _text(agent.get("description")), "scope": source.get("type")}))
    return {"mcp_servers": servers, "plugins": plugins, "skills": skills, "agents": agents}


def merge_runtime(stored, snapshot):
    """Keep tools observed during the turn when a fresh inspect report arrives."""
    result = {**stored, "skills": snapshot["skills"], "plugins": snapshot["plugins"], "agents": snapshot["agents"]}
    observed = {item.get("name"): item for item in stored.get("mcp_servers") or [] if isinstance(item, dict)}
    servers = []
    for server in snapshot["mcp_servers"]:
        previous = observed.pop(server["name"], None) or {}
        tools = [tool for tool in previous.get("tools") or [] if isinstance(tool, str)]
        if tools:
            server = {**server, "tools": tools[:40]}
        if previous.get("status") == "used" and server.get("enabled", True):
            server = {**server, "status": "used"}
        servers.append(server)
    for name, previous in observed.items():
        if previous.get("status") == "used" and isinstance(name, str) and len(servers) < 64:
            servers.append(previous)
    result["mcp_servers"] = servers
    return result


def session_file(native_id, name):
    home = Path(os.environ.get("GROK_HOME", Path.home() / ".grok")).expanduser().resolve()
    root = home / "agent-host" / "sessions"
    path = (root / str(uuid.UUID(native_id)) / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Grok native session file is outside its session store")
    return path


def recorded_effort(native_id, model):
    try:
        with session_file(native_id, "grok-session-effort").open("rb") as stream:
            lines = stream.read(256).decode().splitlines()
        if len(lines) >= 2 and lines[0] == model and lines[1] in EFFORTS:
            return lines[1]
    except (OSError, ValueError):
        pass
    return None


@lru_cache(maxsize=64)
def read_usage_file(path, signature, native_id):
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        return None
    data = json.loads(raw)
    if data.get("sessionId") != native_id:
        return None
    for turn in reversed(data.get("turns") or []):
        usage = snapshot({
            "input_tokens": turn.get("inputTokens"), "output_tokens": turn.get("outputTokens"),
            "total_tokens": turn.get("totalTokens"), "cached_input_tokens": turn.get("cachedReadTokens"),
        }, None)
        if usage and (usage["last"].get("total_tokens") or usage["last"].get("input_tokens")):
            return {**usage, "kind": "grok_turn"}
    return None


def recorded_usage(native_id):
    try:
        path = session_file(native_id, "usage.json")
        stat = path.stat()
        return read_usage_file(path, (stat.st_ino, stat.st_mtime_ns, stat.st_size), native_id)
    except (OSError, ValueError, AttributeError, TypeError):
        return None


async def grok_json(executable, *args, cwd=None):
    process = await asyncio.create_subprocess_exec(
        executable, *args, cwd=cwd, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env={**os.environ, "GROK_DISABLE_AUTOUPDATER": "1"}, **quiet_process_options(),
    )
    try:
        async with asyncio.timeout(15):
            stdout, _ = await process.communicate()
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
        await process.wait()
        raise
    if process.returncode:
        raise ValueError("The Grok CLI could not read the requested runtime information.")
    return json.loads(stdout)


async def grok_mcp_denies(executable, cwd, selection):
    if selection is True:
        return BRIDGE_NAMES
    if not selection:
        return None
    inspected = await grok_json(executable, "inspect", "--json", cwd=cwd)
    servers = inspected.get("mcpServers") if isinstance(inspected, dict) else None
    if not isinstance(servers, list) or any(not isinstance(server, dict) or not isinstance(server.get("name"), str) for server in servers):
        raise ValueError("Grok did not report the workspace MCP inventory.")
    names = {server["name"] for server in servers}
    if not any(selected(selection, name) for name in names - set(BRIDGE_NAMES)):
        raise ValueError("The requested MCP selection did not match any configured Grok server.")
    denied = names - {name for name in names if selected(selection, name)}
    if any(not re.fullmatch(r"[\w .-]+", name) for name in denied):
        raise ValueError("A Grok server name cannot be represented by an exact denial rule.")
    return tuple(sorted(denied | set(BRIDGE_NAMES)))


class RunningTurn(NamedTuple):
    id: str
    process: asyncio.subprocess.Process
    stopped: asyncio.Event
    task: asyncio.Task
    permission_mode: str


class Grok:
    owns = staticmethod(owns)

    def __init__(self, service, data_dir):
        self.service, self.db, self.data_dir = service, service.db, data_dir
        self.running = {}
        self.acp_runs = {}
        self.idle_clients = {}
        self.runtime_cache = {}
        self.runtime_pending = {}
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS grok_sessions (
                id TEXT PRIMARY KEY, native_id TEXT NOT NULL UNIQUE, updated_at REAL NOT NULL,
                model TEXT NOT NULL, effort TEXT, preview TEXT NOT NULL,
                initialized INTEGER NOT NULL DEFAULT 0, inventory TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS grok_subagents (
                id TEXT PRIMARY KEY, root_id TEXT NOT NULL, parent_id TEXT NOT NULL,
                name TEXT NOT NULL, created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS grok_subagents_root ON grok_subagents(root_id);
            CREATE TABLE IF NOT EXISTS grok_context_usage (session_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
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
        available = bool(self.executable())
        return {"id": "grok", "name": "Grok", "available": available,
                "default_model": "grok", "model_description": "Uses the default model from Grok CLI. An explicit native model ID is optional.",
                "can_steer": available,
                "steering_note": "Native workspace turns can be steered. Check agents_status.can_steer for the active turn."}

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

    def permission_requests(self, session_id, turn_id):
        run, acp = self.running.get(session_id), self.acp_runs.get(session_id)
        return acp.permissions.requests() if run and run.id == turn_id and acp and acp.active else []

    def respond_permission(self, session_id, turn_id, request_id, decision):
        run, acp = self.running.get(session_id), self.acp_runs.get(session_id)
        if not run or run.id != turn_id or not acp or not acp.active or run.stopped.is_set():
            raise ValueError("This Grok turn has no live approval channel.")
        acp.permissions.answer(request_id, decision)
        return {"thread_id": session_id, "turn_id": turn_id, "request_id": request_id,
                "decision": decision, "status": "accepted"}

    def active_permission_relay(self, session_id):
        if session_id not in self.running:
            return None
        acp = self.acp_runs.get(session_id)
        return bool(acp and acp.relay_permissions)

    def active_permission_mode(self, session_id):
        active = self.running.get(session_id)
        return active.permission_mode if active else None

    def inventory(self, session_id):
        row = self.db.execute("SELECT inventory FROM grok_sessions WHERE id=?", (session_id,)).fetchone()
        return json.loads(row[0]) if row else {}

    def save_inventory(self, session_id, inventory):
        self.db.execute("UPDATE grok_sessions SET inventory=? WHERE id=?", (json.dumps(inventory, ensure_ascii=False), session_id))
        self.db.commit()

    async def runtime_report(self, cwd, *, refresh=False):
        if not refresh:
            cached = self.runtime_cache.get(cwd)
            if cached and time.monotonic() - cached[0] < 45:
                return cached[1]
            pending = self.runtime_pending.get(cwd)
            if pending:
                return await asyncio.shield(pending)
        executable = self.executable()
        if not executable:
            return None

        async def load():
            try:
                payload = await grok_json(executable, "inspect", "--json", cwd=cwd)
            except (OSError, ValueError, TimeoutError, asyncio.TimeoutError):
                return None
            return payload if isinstance(payload, dict) else None

        task = asyncio.create_task(load())
        self.runtime_pending[cwd] = task
        try:
            payload = await task
        finally:
            self.runtime_pending.pop(cwd, None)
        if payload is not None:
            self.runtime_cache[cwd] = (time.monotonic(), payload)
        return payload

    async def refresh_runtime(self, session_id, cwd, *, refresh=False, session_plugins=(), mcp_denied=None):
        stored = self.inventory(session_id)
        payload = await self.runtime_report(cwd, refresh=refresh)
        if payload is None:
            return stored
        denied = stored.get("mcp_denied") if mcp_denied is None else mcp_denied
        try:
            snapshot = project_runtime(payload, session_plugins=session_plugins or stored.get("session_plugins") or (),
                                       mcp_denied=denied or ())
        except ValueError:
            return stored
        merged = merge_runtime(stored, snapshot)
        if merged != stored:
            self.save_inventory(session_id, merged)
        return merged

    def context_usage(self, session_id):
        row = self.db.execute("SELECT payload FROM grok_context_usage WHERE session_id=?", (session_id,)).fetchone()
        return json.loads(row[0]) if row else None

    async def usage_for(self, session_id):
        if usage := self.context_usage(session_id):
            return usage
        row = self.db.execute("SELECT native_id FROM grok_sessions WHERE id=?", (session_id,)).fetchone()
        return await asyncio.to_thread(recorded_usage, row[0]) if row else None

    def recent_prompts(self, session_id):
        rows = self.db.execute("""
            SELECT item.payload FROM grok_turns turn
            JOIN grok_items item ON item.turn_id=turn.id AND item.id='user'
            WHERE turn.session_id=?
            ORDER BY turn.started_at DESC LIMIT 4
        """, (session_id,))
        return [json.loads(row[0]) for row in rows]

    async def effort_for(self, session_id, model):
        row = self.db.execute("SELECT native_id FROM grok_sessions WHERE id=?", (session_id,)).fetchone()
        return await asyncio.to_thread(recorded_effort, row[0], model) if row else None

    def lineage(self):
        return {row["id"]: {"native_parent_id": row["parent_id"]} for row in self.db.execute("SELECT id,parent_id FROM grok_subagents")}

    def subagent_summaries(self, session_id=None):
        rows = self.db.execute("""
            SELECT n.*, t.status, t.completed_at, a.cwd, a.sandbox, g.model, g.inventory
            FROM grok_subagents n JOIN grok_turns t ON t.session_id=n.id
            JOIN agents a ON a.session_id=n.root_id JOIN grok_sessions g ON g.id=n.root_id
        """ + (" WHERE n.id=?" if session_id else ""), (session_id,) if session_id else ())
        for row in rows:
            yield {
                "id": row["id"], "title": row["name"], "preview": "", "cwd": row["cwd"], "sandbox": row["sandbox"],
                "model": json.loads(row["inventory"]).get("model") or row["model"], "effort": None, "provider": "grok",
                "source": "grok", "origin": "grok", "status": "active" if row["status"] == "inProgress" else "saved",
                "flags": [], "created_at": row["created_at"], "updated_at": row["completed_at"] or row["created_at"], "archived": False,
                "tokens": 0, "revision": f"grok-child:{row['status']}:{self.service.revisions.get(row['id'], 0)}",
                "can_send": False, "can_stop": False, "can_steer": False, "can_steer_queued": False,
                "reason": "This native Grok subagent is managed by its parent.",
            }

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
                "cwd": row["cwd"], "sandbox": row["sandbox"], "model": inventory.get("model") or row["model"], "effort": inventory.get("reasoning_effort") or row["effort"],
                "source": "claude", "origin": "grok", "provider": "grok", "status": status, "flags": [],
                "created_at": row["created_at"], "updated_at": row["updated_at"], "archived": False, "tokens": 0,
                "revision": f"grok:{row['updated_at']}:{self.service.revisions.get(row['id'], 0)}",
                "can_send": available and status != "failed", "can_steer": status != "active" or row["id"] in self.acp_runs,
                "can_steer_queued": row["id"] in self.acp_runs,
                "reason": failure or (None if available else "The Grok executable is unavailable."),
                "activity": self.service.activity.snapshot(row["id"], status, []),
            }

        yield from self.subagent_summaries(session_id)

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

    def transcript_items(self, session_id, payloads):
        workspace = self.db.execute("""
            SELECT cwd FROM agents WHERE session_id=COALESCE(
                (SELECT root_id FROM grok_subagents WHERE id=?), ?)
        """, (session_id, session_id)).fetchone()
        cwd = workspace[0] if workspace else None
        items = []
        for payload in payloads:
            original = json.loads(payload)
            edited = project_edit(original, cwd)
            files, images, links = evidence(original, cwd)
            if edited.get("type") != "fileChange" and files:
                edited = {**edited, "public_paths": files}
            items.append(edited)
            items.extend(companions(original, images, links))
        return items

    def turn(self, row, full):
        result = {"id": row["id"], "status": row["status"], "startedAt": row["started_at"],
                  "completedAt": row["completed_at"], "error": {"message": row["error"]} if row["error"] else None}
        if full:
            rows = self.db.execute("SELECT payload FROM grok_items WHERE turn_id=? ORDER BY rowid", (row["id"],))
            result["items"] = self.transcript_items(row["session_id"], (value[0] for value in rows))
        notice = self.db.execute("SELECT payload FROM grok_items WHERE turn_id=? AND id='permission-notice'",
                                 (row["id"],)).fetchone()
        if notice:
            result["permissionNotice"] = json.loads(notice[0])["notice"]
        if row["status"] == "failed":
            failed = self.db.execute("""
                SELECT payload FROM grok_items WHERE turn_id=? AND json_extract(payload, '$.status')='failed'
                ORDER BY rowid DESC LIMIT 32
            """, (row["id"],))
            block = next((detail for value in failed if (detail := blocked_permission(json.loads(value[0])))), None)
            if not block and notice:
                detail = result["permissionNotice"]
                block = {**detail, "state": "turn_ended", "message": f"{detail['message']} The turn ended."}
            if block:
                result["permissionBlock"] = block
                result["error"] = {"message": block["message"]}
        return result

    async def call(self, method, params):
        session_id = params["threadId"]
        if method == "turn/start":
            return await self.start(session_id, params["input"], model=params.get("model"), effort=params.get("effort"))
        if method == "turn/steer":
            active = self.running.get(session_id)
            acp = self.acp_runs.get(session_id)
            expected = params["expectedTurnId"]
            if not acp or not active or active.id != expected or not acp.active:
                raise RpcError("The original Grok turn is no longer available for steering.", -32602)
            blocks = prompt_blocks(params["input"])
            message_id = params.get("messageId") or str(uuid.uuid4())
            await acp.steer(message_id, grok_prompt(params["input"]), blocks)
            return {"turnId": expected}
        if method == "turn/interrupt":
            if self.db.execute("SELECT 1 FROM grok_subagents WHERE id=?", (session_id,)).fetchone():
                raise RpcError("This native Grok subagent is managed by its parent.", -32602)
            active = self.running.get(session_id)
            if active and active.id == params["turnId"]:
                active.stopped.set()
                await self.terminate(active.process)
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
            items = self.transcript_items(session_id, (row["payload"] for row in rows))
            return {"data": [{"turnId": row["turn_id"], "item": item} for row, item in zip(rows, items)], "nextCursor": cursor}
        raise RpcError("This operation is unavailable through the Grok CLI.", -32601)

    def resident(self, session_id):
        if session_id in self.running:
            return True
        saved = self.idle_clients.get(session_id)
        return bool(saved and not saved[0].reader.done() and saved[0].process.returncode is None)

    async def release_idle(self, session_id):
        saved = self.idle_clients.pop(session_id, None)
        if saved:
            await saved[0].close()

    async def start(self, session_id, inputs, *, model=None, effort=None):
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
        if model is None:
            model, effort = request["model"], request.get("effort")
        sandbox = SANDBOXES[agent["sandbox"]]
        mode = configured_permission_mode(request)
        relay = request.get("relay_permissions", False)
        args = ["--cwd", agent["cwd"], "--permission-mode", mode, "--sandbox", sandbox]
        if sandbox == "workspace":
            # Task is the only allow rule that approves a subagent start. Edit and Write cover the worktree.
            args.extend(("--allow", "Edit(./**)", "--allow", "Write(./**)", "--allow", "Task"))
        selection = request.get("inherit") or {}
        env = {**os.environ, "GROK_DISABLE_AUTOUPDATER": "1"}
        if selection.get("instructions", True) is not True:
            env.update(GROK_CLAUDE_AGENTS_ENABLED="0", GROK_CLAUDE_RULES_ENABLED="0")
        if selection.get("skills", True) is not True or selection.get("plugins", True) is not True:
            env["GROK_CLAUDE_SKILLS_ENABLED"] = "0"
        if selection.get("memories", True) is not True:
            args.append("--no-memory")
        mcp_denied = ["*"]
        if sandbox == "read-only":
            args.extend(("--tools", "read_file,grep,list_dir,glob", "--deny", "MCPTool(*)"))
        else:
            try:
                denied = await grok_mcp_denies(executable, agent["cwd"], selection.get("mcps", True))
            except (OSError, ValueError, TimeoutError) as exc:
                raise RpcError(f"Could not apply the requested Grok MCP selection: {exc}", -32602) from exc
            mcp_denied = ["*"] if denied is None else list(denied)
            if denied is None:
                args.extend(("--deny", "MCPTool(*)"))
                env["GROK_CLAUDE_MCPS_ENABLED"] = "0"
            else:
                for name in denied:
                    args.extend(("--deny", f"MCPTool({name}__*)"))
        model_args = []
        if model != "grok":
            model_args.extend(("--model", model))
        if effort:
            model_args.extend(("--reasoning-effort", effort))
        prompt = grok_prompt(inputs)
        directories = plugin_directories(request)
        turn_id, now = str(uuid.uuid4()), time.time()
        native_id = row["native_id"]
        acp, path = None, None
        events = GrokEvents(inputs[0]["text"])
        events.inventory = {"reasoning_effort": effort} if effort else {}
        events.inventory["mcp_denied"] = mcp_denied
        session_plugins = []
        for item in (request.get("context") or {}).get("plugin_dirs") or []:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not isinstance(item.get("path"), str):
                continue
            try:
                resolved = str(Path(item["path"]).resolve())
            except OSError:
                continue
            if resolved in directories:
                session_plugins.append({"name": item["name"], "path": resolved})
        if session_plugins:
            events.inventory["session_plugins"] = session_plugins
        report = await self.runtime_report(agent["cwd"])
        if report:
            try:
                events.inventory = merge_runtime(events.inventory, project_runtime(
                    report, session_plugins=session_plugins, mcp_denied=mcp_denied))
            except ValueError:
                pass
        launch_key = (executable, args, model_args, relay, directories)
        saved = self.idle_clients.pop(session_id, None)
        if saved:
            client, previous_key = saved
            if (previous_key == launch_key and client.session_id == native_id and not client.reader.done()
                    and client.process.returncode is None and self.service.background_shells.keeps(session_id)):
                acp = client
            else:
                await client.close()
        if not acp and sandbox != "read-only":
            try:
                acp = await GrokAcp.open(executable, args, agent["cwd"], env,
                                         native_id if row["initialized"] else None, model_args, mode,
                                         relay_permissions=relay, plugin_dirs=directories)
            except (RpcError, OSError, TimeoutError) as exc:
                if relay:
                    raise RpcError("Grok could not start the live approval channel. Check the Grok CLI or disable relay_permissions.", -32602) from exc
        if acp:
            process = acp.process
            native_id = acp.session_id
            events.initialized = True
            previous = json.loads(row["inventory"])
            snapshot = {key: events.inventory.get(key) or [] for key in ("mcp_servers", "plugins", "skills", "agents")}
            events.inventory = {**previous, **events.inventory, "model": acp.model or model}
            if "mcp_servers" in events.inventory:
                events.inventory = merge_runtime({**previous, **events.inventory}, snapshot)
            self.db.execute("UPDATE grok_sessions SET native_id=? WHERE id=?", (native_id, session_id))
            self.acp_runs[session_id] = acp
            acp.launch_key = launch_key
            acp.begin(prompt_blocks(inputs))
        else:
            with tempfile.NamedTemporaryFile(mode="w", prefix="grok-prompt-", dir=self.data_dir, encoding="utf-8", delete=False) as stream:
                path = Path(stream.name)
                stream.write(prompt)
            try:
                process = await asyncio.create_subprocess_exec(
                    executable, *args, *model_args, "--resume" if row["initialized"] else "--session-id", native_id,
                    "--output-format", "streaming-messages-json", "--include-partial-messages",
                    "--prompt-file", str(path), cwd=agent["cwd"], stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=64 * 1024 * 1024,
                    env=env, **detached_process_options())
            except (OSError, asyncio.CancelledError) as exc:
                path.unlink(missing_ok=True)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise RpcError("Could not start the Grok CLI. Check the executable and workspace.", -32602) from exc
        self.db.execute("INSERT INTO grok_turns VALUES (?,?,?,NULL,'inProgress',NULL)", (turn_id, session_id, now))
        self.db.execute("UPDATE grok_sessions SET updated_at=? WHERE id=?", (now, session_id))
        self.persist(session_id, turn_id, events)
        turn = {"id": turn_id, "status": "inProgress", "startedAt": now}
        activity = self.service.activity.state(session_id, turn_id)
        activity["turn_started_at"] = now
        self.service.activity.update(activity, {"phase": "working", "label": "Starting turn", "detail": "Grok CLI started"})
        stopped = asyncio.Event()
        task = asyncio.create_task(self.consume(session_id, native_id, agent["cwd"], turn, process, events, path, stopped, acp))
        self.running[session_id] = RunningTurn(turn_id, process, stopped, task, mode)
        return {"turn": turn}

    @staticmethod
    def child_id(turn_id, call_id):
        return PREFIX + str(uuid.uuid5(uuid.UUID(turn_id), call_id))

    async def capture_media(self, events, cwd, turn_id):
        for identity, images in events.media.items():
            preview = {"type": "functionCallOutput", "output": images}
            preview = await self.service.media.enrich(preview, cwd, f"grok:{turn_id}:{identity}")
            events.put({**events.items[identity], **{key: preview[key] for key in ("images", "media_error") if key in preview}})
        events.media.clear()
        for call_id, child in events.children.items():
            await self.capture_media(child, cwd, self.child_id(turn_id, call_id).removeprefix(PREFIX))

    def persist(self, session_id, turn_id, events, *, root_id=None):
        if root_id is None:
            root_id = session_id
        for call_id, child in events.children.items():
            if child.pending() or events.status != "inProgress":
                self.persist_child(session_id, turn_id, events, root_id, call_id, child)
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
        if events.usage_dirty:
            self.db.execute("INSERT INTO grok_context_usage VALUES (?,?) ON CONFLICT(session_id) DO UPDATE SET payload=excluded.payload",
                            (session_id, json.dumps(events.usage)))
            events.usage_dirty = False
        self.db.commit()
        events.status_dirty = False
        self.service.changed(session_id)

    def persist_child(self, parent_id, outer_turn, events, root_id, call_id, child):
        identity = self.child_id(outer_turn, call_id)
        turn_id = identity.removeprefix(PREFIX)
        now = time.time()
        self.db.execute("INSERT INTO grok_subagents VALUES (?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                        (identity, root_id, parent_id, child.child_name, now))
        completed = None if child.status == "inProgress" else now
        self.db.execute("""
            INSERT INTO grok_turns VALUES (?,?,?,?,?,NULL)
            ON CONFLICT(id) DO UPDATE SET status=excluded.status, completed_at=COALESCE(completed_at, excluded.completed_at)
        """, (turn_id, identity, now, completed, child.status))
        marker = {"id": call_id + ":child", "type": "subAgentActivity", "agentThreadId": identity,
                  "agentPath": child.child_name, "kind": "working" if child.status == "inProgress" else child.status}
        if events.items.get(marker["id"]) != marker:
            events.put(marker)
        self.persist(identity, turn_id, child, root_id=root_id)

    async def consume(self, session_id, native_id, cwd, turn, process, events, path, stopped, acp=None):
        turn_id = turn["id"]
        error = None
        read = None
        published = time.monotonic()
        saw_init = False
        try:
            while True:
                read = read or asyncio.create_task(acp.events.get() if acp else process.stdout.readline())
                done, _ = await asyncio.wait((read,), timeout=0.3 if events.pending() else None)
                if done:
                    line = read.result()
                    read = None
                    if not line:
                        break
                    try:
                        event = line if acp else json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(event, dict):
                        events.feed(event, native_id)
                        if events.session_mismatch:
                            error = "Grok returned another session ID. The response was not attached."
                            await self.terminate(process)
                            break
                        if events.initialized and not saw_init:
                            saw_init = True
                            if path:
                                path.unlink(missing_ok=True)
                            if effort := await asyncio.to_thread(recorded_effort, native_id, events.inventory.get("model")):
                                events.inventory["reasoning_effort"] = effort
                if events.pending() and time.monotonic() - published >= .25:
                    await self.capture_media(events, cwd, turn_id)
                    self.persist(session_id, turn_id, events)
                    self.service.activity.hydrate(session_id, {**turn, "items": list(events.items.values())})
                    published = time.monotonic()
            code = 0 if acp else await asyncio.wait_for(process.wait(), timeout=15)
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
            if path:
                path.unlink(missing_ok=True)
            status = "interrupted" if stopped.is_set() else "failed" if error else "completed"
            if acp:
                self.acp_runs.pop(session_id, None)
                if (status == "completed" and self.service.background_shells.keeps(session_id)
                        and not acp.reader.done() and acp.process.returncode is None):
                    self.idle_clients[session_id] = (acp, acp.launch_key)
                else:
                    await acp.close()
            events.finish(status)
            await self.capture_media(events, cwd, turn_id)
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
        for turn in running:
            turn.stopped.set()
        await asyncio.gather(*(self.terminate(turn.process) for turn in running))
        await asyncio.gather(*(turn.task for turn in running))
        await asyncio.gather(*(self.release_idle(sid) for sid in list(self.idle_clients)))
