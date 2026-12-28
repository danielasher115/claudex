"""Own the ACP connection for a live native Grok turn."""
import asyncio
import contextlib
import itertools
import json

from .grok_events import native_approval_refusal
from .grok_permissions import CHOICES, GrokPermissions
from .platform import detached_process_options
from .rpc import RpcError


class GrokAcp:
    def __init__(self, process, relay_permissions=False):
        self.process = process
        self.session_id = None
        self.events = asyncio.Queue()
        self.responses = {}
        self.sequence = itertools.count(1)
        self.prompt_task = None
        self.permission_refused = False
        self.relay_permissions = relay_permissions
        self.permissions = GrokPermissions()
        self.permission_tasks = set()
        self.interjections = set()
        self.reader = asyncio.create_task(self.read())

    @classmethod
    async def open(cls, executable, args, cwd, env, native_id, model_args, mode, *, relay_permissions=False, plugin_dirs=()):
        command = [executable, *args, "agent", *model_args]
        for directory in plugin_dirs:
            command.extend(("--plugin-dir", directory))
        command.append("stdio")
        process = await asyncio.create_subprocess_exec(
            *command, cwd=cwd, env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=64 * 1024 * 1024, **detached_process_options(),
        )
        client = cls(process, relay_permissions)
        try:
            async with asyncio.timeout(12):
                await client.request("initialize", {
                    "protocolVersion": 1, "clientCapabilities": {},
                    "clientInfo": {"name": "claudex", "version": "1"},
                    # Grok dismisses a tool approval without sending it when this session is marked
                    # non-interactive. Claudex always answers session/request_permission.
                    "_meta": {"startupHints": {"nonInteractive": False}},
                })
                params = {"cwd": cwd, "mcpServers": [],
                          "_meta": {"noReplay": True, "autoMode": mode == "auto", "yoloMode": False}}
                if native_id:
                    params["sessionId"] = native_id
                    info = await client.request("session/load", params)
                    client.session_id = native_id
                else:
                    info = await client.request("session/new", params)
                    client.session_id = info.get("sessionId")
                if not isinstance(client.session_id, str) or not client.session_id:
                    raise RpcError("Grok ACP did not confirm the session.", -32602)
                models = info.get("models") or {}
                client.model = models.get("currentModelId")
                for option in info.get("configOptions") or []:
                    if option.get("id") == "model" and isinstance(option.get("currentValue"), str):
                        client.model = option["currentValue"]
        except BaseException:
            await client.close()
            raise
        return client

    async def send(self, frame):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **frame}, ensure_ascii=False).encode() + b"\n")
        await self.process.stdin.drain()

    async def request(self, method, params):
        identity = next(self.sequence)
        future = self.responses[identity] = asyncio.get_running_loop().create_future()
        try:
            await self.send({"id": identity, "method": method, "params": params})
            return await future
        finally:
            self.responses.pop(identity, None)

    async def read(self):
        try:
            while line := await self.process.stdout.readline():
                try:
                    frame = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(frame, dict):
                    continue
                method = frame.get("method")
                identity = frame.get("id")
                params = frame.get("params") or {}
                if method and identity is not None:
                    if method == "session/request_permission":
                        permission = asyncio.create_task(self.request_permission(identity, params))
                        self.permission_tasks.add(permission)
                        permission.add_done_callback(self.permission_tasks.discard)
                    else:
                        await self.send({"id": identity, "error": {"code": -32601, "message": "Unsupported client request"}})
                    continue
                if method == "session/update" and self.active and isinstance(params.get("update"), dict):
                    update = params["update"]
                    if params.get("sessionId") in (self.session_id, None) and self.relay_permissions:
                        self.permissions.observe(update)
                    if update.get("status") == "failed" and native_approval_refusal(
                            update.get("rawOutput") or update.get("content")):
                        self.permission_refused = True
                    self.events.put_nowait({"type": "acp_update", "update": update, "session_id": params.get("sessionId")})
                    continue
                if method in ("x.ai/session/interjection", "_x.ai/session/interjection") and params.get("sessionId") == self.session_id:
                    identity = params.get("interjectionId") or params.get("id")
                    if identity:
                        self.interjections.add(identity)
                    if isinstance(params.get("text"), str):
                        self.events.put_nowait({"type": "acp_interjection", "text": params["text"], "id": identity})
                    continue
                future = self.responses.get(identity)
                if future is not None and not future.done():
                    error = frame.get("error")
                    if error:
                        future.set_exception(RpcError(error.get("message", "Grok ACP request failed"), error.get("code")))
                    else:
                        future.set_result(frame.get("result") or {})
        except (OSError, ValueError, KeyError):
            pass
        finally:
            for future in self.responses.values():
                if not future.done():
                    future.set_exception(RpcError("The Grok ACP connection closed."))

    async def request_permission(self, identity, params):
        outcome = {"outcome": "cancelled"}
        if self.active and params.get("sessionId") == self.session_id:
            options = {}
            for option in params.get("options") or []:
                if isinstance(option, dict) and option.get("kind") in CHOICES:
                    option_id = option.get("optionId")
                    if isinstance(option_id, str) and option_id:
                        options.setdefault(option["kind"], option_id)
            call = params.get("toolCall")
            call = call if isinstance(call, dict) else {}
            decision = "reject_once"
            if self.relay_permissions and "allow_once" in options:
                detail = self.permissions.describe(call)
                decisions = [kind for kind in ("allow_once", "reject_once") if kind in options or kind == "reject_once"]
                decision = await self.permissions.ask(detail, decisions)
            if self.active and decision in options:
                outcome = {"outcome": "selected", "optionId": options[decision]}
            if decision != "allow_once":
                rejected = outcome["outcome"] == "selected"
                self.permission_refused = True
                self.events.put_nowait({"type": "acp_permission_refusal", "toolCall": call, "rejected": rejected})
        with contextlib.suppress(OSError):
            await self.send({"id": identity, "result": {"outcome": outcome}})

    @property
    def active(self):
        return self.prompt_task is not None and not self.prompt_task.done() and not self.reader.done()

    def begin(self, prompt):
        self.interjections.clear()
        self.permissions.tool_calls.clear()
        self.prompt_task = asyncio.create_task(self.prompt(prompt))

    async def prompt(self, content):
        result = {"type": "result", "is_error": True}
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        try:
            for recovering in (False, True):
                self.permission_refused = False
                if recovering:
                    blocks = [{"type": "text", "text": (
                        "A tool call was refused by the permission policy. Do not retry that action or work around the refusal. "
                        "Follow the original request's instructions for a refusal. If they allow it, complete any remaining work "
                        "with permitted tools. Report the block if it prevents completion."
                    )}]
                response = await self.request("session/prompt", {"sessionId": self.session_id, "prompt": blocks})
                stop_reason = response.get("stopReason")
                if stop_reason != "cancelled" or recovering or not self.permission_refused:
                    break
            result.update(stop_reason=stop_reason, is_error=stop_reason not in ("end_turn", "max_tokens"))
        except (RpcError, OSError) as exc:
            result["errors"] = [str(exc)]
        finally:
            self.events.put_nowait(result)
            self.events.put_nowait(None)

    async def steer(self, identity, text, content):
        if not self.active:
            raise RpcError("The original Grok turn already ended.", -32602)
        async with asyncio.timeout(12):
            response = await self.request("_x.ai/interject", {
                "sessionId": self.session_id, "text": text, "interjectionId": identity, "content": content,
            })
        if response.get("result", response).get("status") not in ("queued", "accepted"):
            raise RpcError("Grok did not accept the steer.")
        if not self.active and identity not in self.interjections:
            raise RpcError("Grok ended the turn before delivery could be confirmed.")

    async def close(self):
        if self.prompt_task and not self.prompt_task.done():
            self.prompt_task.cancel()
            await asyncio.gather(self.prompt_task, return_exceptions=True)
        for task in self.permission_tasks:
            task.cancel()
        await asyncio.gather(*self.permission_tasks, return_exceptions=True)
        self.process.stdin.close()
        if self.process.returncode is None:
            try:
                await asyncio.wait_for(self.process.wait(), 1)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self.process.terminate()
                try:
                    await asyncio.wait_for(self.process.wait(), 3)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        self.process.kill()
                    await self.process.wait()
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
