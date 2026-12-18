from .platform import configure_stdio
import asyncio
import json
import sys
from urllib.parse import quote

from . import __version__
from .client import call, endpoint
from .interfaces import tools
from .delivery import steer_receipt
from .mcp_tasks import Tasks, tool_result
from .guide import SKILL_NAME, SKILL_URI, read_skill

VERSION = "2026-07-28"
TASKS = "io.modelcontextprotocol/tasks"
LEGACY = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
INFO = {"name": "claudex", "version": __version__}
INSTRUCTIONS = (
    "Claudex launches and manages local Codex and Grok agents. Read protocol_guide once for the bundled Claudex skill. "
    "When selecting a Codex model in agents_launch, use a family name such as astra, sol, luna or terra from models_list.model_aliases. "
    "Each family resolves to its latest advertised model. Use a versioned ID only if the user asks for a specific version. "
    "For Grok, call agents_launch with provider=grok and omit model to use the native Grok CLI default. "
    "Grok uses its own login and resumes the same session for follow-ups. Update its subsequent approval policy using agents_set_model with permission_mode. "
    "Default Codex effort is high. Give the agent a focused prompt and any needed session_summary. "
    "Use agents_set_model only when the user asks or keeping this thread is clearly more suitable than starting fresh. "
    "It applies on a subsequent Claudex turn. Switching can write a fresh prompt cache and increase token usage. "
    "Keep inherit_context=true for normal Codex and Grok delegation so caller rules, memories, skills and "
    "a digest-checked public transcript reference are inherited. A task brief, plan or second opinion still uses inheritance. Inspect inherited_context or the task receipt for handoff status and counts. "
    "Use inherit for a partial handoff and account_usage for both plans. "
    "inherit_context=false deliberately creates an isolated handoff; never use it silently to bypass an export error. "
    "Save thread/turn/message handles or the MCP taskId. Continue parent work and wait on those exact handles with agents_wait "
    "(up to 60 seconds), or tasks/get for an MCP task. A steer returns a receipt on delivery. Get the report from the original turn. "
    "Status, attach, wait and result use compact summaries by default; final reports are complete. Use fields for exact selected "
    "values or detail=full for commands, patches, queued-message text and inherited source inventories. "
    "Code Mode callers can batch independent read calls, keep handles in JavaScript, wait locally across running responses, "
    "and return only changed states or final reports. Do not print full responses or keep polling Claude for unchanged progress. "
    "Tools return structuredContent and compatible JSON text; errors have isError=true. "
    "Recover lost handles with agents_list (newest first; filter=all for history), then observational agents_attach; do not relaunch accepted work. "
    "Steer active turns when can_steer is true: submit guidance now without stopping the active run. Codex reads it at an input boundary. mode=queue waits until current work finishes before starting a follow-up iteration, possibly much later; choose it only intentionally. agents_steer delivers an existing queued message into current work without resending it. "
    "Use exact turn/message cancellation or tasks/cancel for one task, agents_stop for an agent and descendants. "
    "For Grok jobs that may request approval, pass relay_permissions=true and use agents_wait on the exact turn. "
    "When it returns waiting_on_approval, inspect the native action and use agents_respond_permission once. "
    "Approve only an exact action the user authorized, or ask the user. Codex approvals stay with the original native client. "
    "The installed skill/hook settings reload live; reconnect only this MCP through /mcp after server/tool updates, retaining the conversation."
)


class Bridge:
    def __init__(self, operation, dashboard_url="http://127.0.0.1:8766"):
        self.operation = operation
        self.tasks = Tasks(operation, dashboard_url)
        self.mutations = {}

    async def mutate(self, request_id, name, coroutine):
        mutation = asyncio.create_task(coroutine)
        self.mutations[request_id] = (name, mutation)
        return await asyncio.shield(mutation)

    async def cancel_request(self, request_id):
        mutation = self.mutations.get(request_id)
        if not mutation:
            return
        name, pending = mutation
        receipt = await asyncio.shield(pending)
        if task_id := receipt.get("taskId"):
            await self.tasks.cancel(task_id)
        elif name == "agents_send" and steer_receipt(receipt.get("thread_id"), receipt):
            return
        elif turn_id := receipt.get("turn_id"):
            await self.operation("agents.cancel", {"thread_id": receipt.get("thread_id"), "turn_id": turn_id})
        elif name == "agents_send" and receipt.get("id"):
            await self.operation("agents.cancel", {"thread_id": receipt.get("thread_id"), "message_id": receipt["id"]})

    async def handle(self, message):
        request_id = message.get("id")
        if request_id is None:
            return None
        method = message.get("method")
        modern = False
        try:
            params = message.get("params") or {}
            if not isinstance(params, dict):
                raise TypeError("Expected object parameters")
            meta = params.get("_meta") or {}
            if not isinstance(meta, dict):
                raise TypeError("Expected object metadata")
            version = meta.get("io.modelcontextprotocol/protocolVersion")
            modern = version is not None or method == "server/discover"
            if version is not None and version != VERSION:
                return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32022, "message": "Unsupported protocol version",
                        "data": {"supported": [VERSION], "requested": version}}}
            if method == "server/discover":
                result = {"resultType": "complete", "supportedVersions": [VERSION],
                          "capabilities": {"tools": {}, "resources": {}, "extensions": {TASKS: {}}},
                          "_meta": {"io.modelcontextprotocol/serverInfo": INFO}, "instructions": INSTRUCTIONS,
                          "ttlMs": 3600000, "cacheScope": "public"}
            elif method == "initialize":
                requested = params.get("protocolVersion")
                result = {"protocolVersion": requested if requested in LEGACY else "2025-11-25",
                          "capabilities": {"tools": {}, "resources": {}}, "serverInfo": INFO, "instructions": INSTRUCTIONS}
                modern = False
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": tools()}
            elif method == "resources/list":
                result = {"resources": [{"uri": SKILL_URI, "name": SKILL_NAME, "title": "Claudex delegation skill", "description": "Claude Code guidance for launching, monitoring and cancelling Codex workers.", "mimeType": "text/markdown"}]}
            elif method == "resources/read":
                if params.get("uri") != SKILL_URI:
                    raise ValueError("Unknown resource URI")
                result = {"contents": [{"uri": SKILL_URI, "mimeType": "text/markdown", "text": read_skill()}]}
            elif method == "tasks/get" and modern:
                result = await self.tasks.get(params.get("taskId"))
            elif method == "tasks/cancel" and modern:
                await self.tasks.cancel(params.get("taskId"))
                result = {}
            elif method == "tools/call":
                name = params.get("name")
                arguments = params.get("arguments") or {}
                if not isinstance(arguments, dict):
                    raise ValueError("Expected object tool arguments")
                if name not in {tool["name"] for tool in tools()}:
                    raise ValueError("Unknown tool")
                capabilities = meta.get("io.modelcontextprotocol/clientCapabilities") or {}
                opted_in = modern and TASKS in capabilities.get("extensions", {})
                if opted_in and name in ("agents_launch", "agents_send"):
                    task = await self.mutate(request_id, name, self.tasks.start(name, arguments))
                    result = {**task, "resultType": "task"}
                else:
                    operation = self.operation(name.replace("_", ".", 1), arguments)
                    data = await self.mutate(request_id, name, operation) if name in ("agents_launch", "agents_send") else await operation
                    if name == "agents_attach":
                        data = {**data, "dashboard_url": f"{self.tasks.dashboard_url}/sessions/{quote(data['thread_id'], safe='')}"}
                    result = tool_result(data, isinstance(data, dict) and data.get("status") in ("failed", "interrupted", "uncertain"))
            else:
                return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Method not found"}}
            if modern and "resultType" not in result:
                result["resultType"] = "complete"
            if modern and isinstance(result.get("result"), dict):
                result["result"]["resultType"] = "complete"
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except Exception as exc:  # noqa: BLE001 - Keep transport errors inside their JSON-RPC response.
            if method == "tools/call":
                result = tool_result({"error": str(exc)}, True)
                if modern:
                    result["resultType"] = "complete"
                return {"jsonrpc": "2.0", "id": request_id, "result": result}
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602 if isinstance(exc, (ValueError, TypeError, KeyError)) else -32603, "message": str(exc)}}
        finally:
            self.mutations.pop(request_id, None)


def run(port, data_dir):
    configure_stdio()
    def emit(value):
        if value is not None:
            print(json.dumps(value), flush=True)

    async def main():
        pending = {}
        cancellations = set()
        async def operation(method, params):
            return await asyncio.to_thread(call, method, params, port, data_dir)
        bridge = Bridge(operation, dashboard_url=endpoint(port, data_dir)[1])
        async def handle(message):
            emit(await bridge.handle(message))
        async def cancel(request_id):
            try:
                await bridge.cancel_request(request_id)
            except Exception as exc:  # noqa: BLE001 - Keep transport errors inside their JSON-RPC response.
                print(f"Could not cancel Codex task: {exc}", file=sys.stderr, flush=True)
            task = pending.get(request_id)
            if task:
                task.cancel()
        try:
            while line := await asyncio.to_thread(sys.stdin.readline):
                try:
                    message = json.loads(line)
                    if not isinstance(message, dict):
                        continue
                    if message.get("method") == "notifications/cancelled":
                        task = asyncio.create_task(cancel(message.get("params", {}).get("requestId")))
                        cancellations.add(task)
                        task.add_done_callback(cancellations.discard)
                    elif "id" in message:
                        task = asyncio.create_task(handle(message))
                        pending[message["id"]] = task
                        task.add_done_callback(lambda _, rid=message["id"]: pending.pop(rid, None))
                except (ValueError, TypeError):
                    continue
        finally:
            # The daemon owns accepted work; closing stdio only ends local request waiters.
            await asyncio.gather(*list(cancellations), return_exceptions=True)
            remaining = list(pending.values())
            for task in remaining:
                task.cancel()
            await asyncio.gather(*remaining, return_exceptions=True)
    asyncio.run(main())
