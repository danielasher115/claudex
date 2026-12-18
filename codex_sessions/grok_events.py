"""Project Grok's Messages stream into the dashboard conversation item format."""
import json
import re

from .context_usage import snapshot


DELEGATION_TOOLS = {"agent", "task", "spawn_subagent"}
COMMAND_TOOLS = {"bash", "shell", "run_terminal_cmd", "run_terminal_command"}
MCP_WRAPPERS = {"use_tool", "calldynamictool"}
MAX_STREAM_ARGUMENTS = 1024 * 1024
PATH_ARGUMENTS = ("path", "file_path", "target_file")


def tool_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(part["text"] for part in value if isinstance(part, dict) and part.get("type") in ("text", "inputText") and isinstance(part.get("text"), str))
    return json.dumps(value, ensure_ascii=False)


def permission_tool(*candidates):
    return next((name for name in candidates if isinstance(name, str)
                 and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name)), "tool call")


def native_approval_refusal(raw):
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    text = text[:8192].lower()
    return ("no one can approve this action in a non-interactive session" in text
            or "the approval ended without an answer" in text and "approval was dismissed" in text)


def classify_tool(name, arguments):
    """Map Grok's internal tool name onto the dashboard's command, MCP, or tool card."""
    arguments = arguments if isinstance(arguments, dict) else {}
    native = arguments.get("tool_name") if str(name) in ("use_tool", "CallDynamicTool") else None
    if not isinstance(native, str) or not native:
        native = name if isinstance(name, str) else "tool"
    item = {"tool": native}
    folded = native.casefold()
    if folded in COMMAND_TOOLS:
        command = arguments.get("command") or arguments.get("cmd")
        item.update(type="commandExecution", command=command if isinstance(command, str) else native, aggregatedOutput="")
    elif "__" in native:
        server, tool = native.split("__", 1)
        item.update(type="mcpToolCall", server=server, tool=tool)
    else:
        item["type"] = "dynamicToolCall"
    return item


def image_payloads(content):
    images = []
    if not isinstance(content, list):
        return images
    for block in content:
        if not isinstance(block, dict) or len(images) >= 20:
            continue
        candidates = [block]
        if isinstance(block.get("content"), dict):
            candidates.append(block["content"])
        if isinstance(block.get("source"), dict):
            candidates.append(block["source"])
        for candidate in candidates:
            if candidate.get("type") not in ("image", "base64") or not isinstance(candidate.get("data"), str) or not candidate["data"]:
                continue
            images.append({"type": "image", "data": candidate["data"], "mimeType": candidate.get("mimeType") or candidate.get("media_type") or "image/png"})
            break
    return images[:20]


def tool_path(arguments):
    if not isinstance(arguments, dict):
        return None
    return next((arguments[key] for key in PATH_ARGUMENTS if isinstance(arguments.get(key), str)), None)


def blocked_permission(item):
    if item.get("status") != "failed":
        return None
    native = item.get("result") or item.get("contentItems") or item.get("aggregatedOutput")
    if isinstance(native, dict):
        native = native.get("content")
    text = tool_text(native)[:2048].lower()
    if not (re.search(r"\b(?:headless|non[- ]interactive)\b", text)
            and re.search(r"\b(?:approval|approve|permission)\b", text)):
        return None
    native_mcp = re.search(r"User rejected MCP: ([a-zA-Z0-9_.-]+)", tool_text(native)[:2048])
    tool = permission_tool(native_mcp[1] if native_mcp else item.get("tool"))
    return {
        "tool": tool,
        "state": "turn_ended",
        "message": f"Grok ended the turn because {tool} required approval in its background session.",
    }


def prompt_usage(message, window=None):
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return None
    counts = {key: value for key, value in usage.items() if type(value) is int and value >= 0}
    if "input_tokens" not in counts:
        return None
    cached = counts.get("cache_read_input_tokens", 0)
    written = counts.get("cache_creation_input_tokens", 0)
    full_input = counts["input_tokens"] + cached + written
    if full_input <= 0:
        return None
    return snapshot({
        "input_tokens": full_input, "cached_input_tokens": cached, "cache_write_input_tokens": written,
        "output_tokens": counts.get("output_tokens", 0),
        "total_tokens": full_input + counts.get("output_tokens", 0),
    }, message.get("context_window") or window)


class GrokEvents:
    def __init__(self, user_text):
        self.items = {"user": {"id": "user", "type": "userMessage", "content": [{"type": "text", "text": user_text}]}}
        self.dirty = dict.fromkeys(self.items)
        self.message = 0
        self.partial_message = False
        self.blocks = {}
        self.tool_args = {}
        self.response_usage = {}
        self.result = None
        self.inventory = {}
        self.usage = None
        self.usage_dirty = False
        self.initialized = False
        self.session_mismatch = False
        self.children = {}
        self.child_sessions = {}
        self.native_session = None
        self.acp_text = None
        self.media = {}
        self.status = "inProgress"
        self.status_dirty = False
        self.child_name = "Subagent"

    def put(self, item):
        self.items[item["id"]] = item
        self.dirty[item["id"]] = None

    def block(self, block, index):
        kind = block.get("type")
        identity = f"message-{self.message}-{index}"
        if kind == "text":
            self.put({"id": identity, "type": "agentMessage", "text": block.get("text", ""), "phase": "commentary"})
            return identity
        elif kind == "thinking":
            self.put({"id": identity, "type": "reasoning", "summary": [], "content": [block.get("thinking", "")]})
            return identity
        elif kind in ("tool_use", "server_tool_use"):
            arguments = block.get("input") if isinstance(block.get("input"), dict) else {}
            item = {"id": block["id"], "arguments": arguments, "status": "inProgress", **classify_tool(block.get("name"), arguments)}
            previous = self.items.get(item["id"], {})
            self.put({**item, **{key: previous[key] for key in ("result", "status", "contentItems", "aggregatedOutput") if key in previous}})
            self.observe_tool(item["tool"], item.get("server"))
            if str(item["tool"]).casefold() in DELEGATION_TOOLS:
                self.child(item["id"], self)
            return item["id"]

    def observe_tool(self, name, server=None):
        if isinstance(name, str) and name and name not in ("use_tool", "CallDynamicTool"):
            tools = self.inventory.setdefault("tools", [])
            if name not in tools and len(tools) < 64:
                tools.append(name)
        if isinstance(server, str) and server:
            servers = self.inventory.setdefault("mcp_servers", [])
            found = next((item for item in servers if isinstance(item, dict) and item.get("name") == server), None)
            if found is None and len(servers) < 64:
                found = {"name": server, "status": "used", "enabled": True, "tools": []}
                servers.append(found)
            if found is not None:
                found["status"] = "used"
                tools = found.setdefault("tools", [])
                tool_name = name.split("__", 1)[-1] if isinstance(name, str) and "__" in name else name
                if isinstance(tool_name, str) and tool_name and tool_name not in tools and len(tools) < 40:
                    tools.append(tool_name)

    def observe_usage(self, message):
        usage = prompt_usage(message, self.inventory.get("context_window"))
        if usage and usage != self.usage:
            self.usage, self.usage_dirty = usage, True

    def finish_message(self):
        self.message += 1
        self.partial_message = False
        self.blocks.clear()
        self.tool_args.clear()
        self.response_usage.clear()

    def finish_arguments(self, index):
        fragments = self.tool_args.pop(index, None)
        item = self.items.get(self.blocks.get(index))
        if not fragments or not item:
            return
        try:
            arguments = json.loads(fragments)
        except ValueError:
            return
        if not isinstance(arguments, dict):
            return
        updated = {**item, "arguments": arguments}
        if item.get("tool") in ("use_tool", "CallDynamicTool"):
            updated.update(classify_tool(item.get("tool"), arguments))
        elif updated.get("type") == "commandExecution" and isinstance(arguments.get("command"), str):
            updated["command"] = arguments["command"]
        self.put(updated)
        self.observe_tool(updated.get("tool"), updated.get("server"))

    def partial(self, event):
        kind, index = event.get("type"), event.get("index", 0)
        if kind == "message_start":
            if self.partial_message:
                self.finish_message()
            self.partial_message = True
            message = event.get("message") or {}
            usage = message.get("usage")
            if isinstance(usage, dict):
                self.response_usage.update(usage)
            self.observe_usage(message)
        elif kind == "content_block_start":
            self.partial_message = True
            self.blocks[index] = self.block(event["content_block"], index)
        elif kind == "content_block_delta":
            delta = event["delta"]
            item = self.items.get(self.blocks.get(index))
            if not item:
                return
            if delta.get("type") == "text_delta" and item["type"] == "agentMessage":
                self.put({**item, "text": item["text"] + delta.get("text", "")})
            elif delta.get("type") == "thinking_delta" and item["type"] == "reasoning":
                self.put({**item, "content": [item["content"][0] + delta.get("thinking", "")]})
            elif delta.get("type") == "input_json_delta" and isinstance(delta.get("partial_json"), str):
                fragments = self.tool_args.get(index, "")
                part = delta["partial_json"]
                if fragments is not None:
                    self.tool_args[index] = fragments + part if len(fragments) + len(part) <= MAX_STREAM_ARGUMENTS else None
        elif kind == "content_block_stop":
            self.finish_arguments(index)
        elif kind == "message_delta" and isinstance(event.get("usage"), dict):
            self.response_usage.update(event["usage"])
            self.observe_usage({"usage": self.response_usage})
        elif kind == "message_stop":
            for index in tuple(self.tool_args):
                self.finish_arguments(index)
            # The completed assistant frame follows this envelope and reconciles the same items.

    def observe_result_usage(self, event):
        models = event.get("modelUsage")
        model = self.inventory.get("model")
        row = models.get(model) if isinstance(models, dict) and model else None
        if row is None and isinstance(models, dict) and len(models) == 1:
            row = next(iter(models.values()))
        window = row.get("contextWindow") if isinstance(row, dict) else None
        window = window if type(window) is int and window > 0 else None
        if self.usage is None and (usage := prompt_usage(event, window)):
            usage["kind"] = "grok_turn"
            self.usage, self.usage_dirty = usage, True
        elif self.usage and window and self.usage.get("model_context_window") != window:
            self.usage = {**self.usage, "model_context_window": window}
            self.usage_dirty = True

    def tool_result(self, block):
        item = self.items.get(block.get("tool_use_id"))
        if not item:
            return
        failed = bool(block.get("is_error"))
        content = block.get("content", "")
        output = tool_text(content)
        item = {**item, "status": "failed" if failed else "completed"}
        if item["type"] == "commandExecution":
            item["aggregatedOutput"] = output
        elif item["type"] == "mcpToolCall":
            item["result"] = {"content": [{"type": "text", "text": output}]}
        else:
            item["contentItems"] = [{"type": "inputText", "text": output}]
        self.put(item)
        images = image_payloads(content if isinstance(content, list) else [])
        if images:
            self.media[item["id"]] = images
        path = tool_path(item.get("arguments"))
        if (not failed and isinstance(path, str) and str(item.get("tool") or "").casefold() in ("read", "read_file")
                and images and path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"))):
            self.put({"id": item["id"] + "-image", "type": "imageView", "path": path})
        self.note_child_session(item.get("id"), content)

    def note_child_session(self, call_id, content):
        tool = self.items.get(call_id) or {}
        if str(tool.get("tool") or "").casefold() not in DELEGATION_TOOLS or not isinstance(call_id, str):
            return
        text = tool_text(content)
        try:
            parsed = json.loads(text) if text[:1] in "{[" else None
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            return
        found = next((parsed[key] for key in ("subagent_id", "child_session_id", "agent_id", "session_id")
                      if isinstance(parsed.get(key), str) and parsed[key]), None)
        if found:
            self.child_sessions[found] = call_id

    def owner(self, call_id):
        if call_id in self.items:
            return self
        return next((owner for child in self.children.values() if (owner := child.owner(call_id))), None)

    def child(self, call_id, owner):
        if call_id not in owner.children:
            tool = owner.items.get(call_id) or {}
            arguments = tool.get("arguments") or {}
            prompt = arguments.get("prompt") or arguments.get("task") or arguments.get("description") or "Delegated Grok task"
            child = owner.children[call_id] = GrokEvents(str(prompt))
            child.child_name = str(arguments.get("description") or arguments.get("name") or "Grok subagent")[:180]
        return owner.children[call_id]

    def pending(self):
        return bool(self.dirty or self.status_dirty or self.usage_dirty or any(child.pending() for child in self.children.values()))

    def complete_tool(self, block):
        self.tool_result(block)
        call_id = block.get("tool_use_id")
        tool = self.items.get(call_id) or {}
        if (tool.get("tool") or "").casefold() in DELEGATION_TOOLS:
            child = self.child(call_id, self)
            if len(child.items) == 1 and (output := tool_text(block.get("content", ""))):
                child.put({"id": "result", "type": "agentMessage", "text": output, "phase": "final_answer"})
            child.finish("failed" if block.get("is_error") else "completed")

    def acp_update(self, update):
        kind = update.get("sessionUpdate")
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            text = (update.get("content") or {}).get("text")
            if not isinstance(text, str) or not text:
                return
            item_type = "agentMessage" if kind == "agent_message_chunk" else "reasoning"
            current = self.items.get(self.acp_text)
            if not current or current["type"] != item_type:
                self.acp_text = f"acp-text-{self.message}"
                self.message += 1
                current = {"id": self.acp_text, "type": item_type, "text": ""} if item_type == "agentMessage" else {
                    "id": self.acp_text, "type": item_type, "summary": [], "content": [""],
                }
            if item_type == "agentMessage":
                self.put({**current, "text": current["text"] + text, "phase": "commentary"})
            else:
                self.put({**current, "content": [current["content"][0] + text]})
        elif kind in ("tool_call", "tool_call_update") and update.get("toolCallId"):
            self.acp_text = None
            identity = update["toolCallId"]
            item = self.items.get(identity) or {}
            metadata = (update.get("_meta") or {}).get("x.ai/tool") or {}
            native_name = metadata.get("name") if isinstance(metadata, dict) else None
            name = item.get("tool") or native_name or update.get("title") or "tool"
            arguments = update.get("rawInput")
            if kind == "tool_call" or not item:
                self.block({"type": "tool_use", "id": identity, "name": name,
                            "input": arguments if isinstance(arguments, dict) else {}}, 0)
            status = update.get("status")
            if status in ("completed", "failed"):
                content = [block["content"] for block in update.get("content") or []
                           if block.get("type") == "content" and isinstance(block.get("content"), dict)]
                output = update.get("rawOutput")
                if output is not None:
                    content = [block for block in content if block.get("type") != "text"]
                    content.insert(0, {"type": "text", "text": tool_text(output)})
                self.complete_tool({"tool_use_id": identity, "is_error": status == "failed", "content": content})
                if status == "failed" and (block := blocked_permission(self.items.get(identity, {}))):
                    tool = block["tool"]
                    self.put({"id": "permission-notice", "type": "permissionNotice", "notice": {
                        "tool": tool, "state": "refused", "message": f"Grok's native runtime refused approval for {tool}."
                    }})
        elif kind == "usage_update":
            used, size = update.get("used"), update.get("size")
            if type(used) is int and used >= 0:
                self.usage = snapshot({"total_tokens": used}, size)
                self.usage_dirty = True

    def route_child_update(self, update, session_id):
        parent = update.get("parentToolCallId")
        meta = update.get("_meta") if isinstance(update.get("_meta"), dict) else {}
        if not isinstance(parent, str) or not parent:
            parent = meta.get("parentToolCallId") or meta.get("x.ai/parentToolCallId")
        call_id = parent if isinstance(parent, str) and parent else self.child_sessions.get(session_id)
        if not isinstance(call_id, str) or not call_id:
            return False
        tool = (self.owner(call_id) or self).items.get(call_id) or self.items.get(call_id) or {}
        delegated = str(tool.get("tool") or "").casefold() in DELEGATION_TOOLS or call_id in self.child_sessions.values()
        if not delegated:
            return False
        owner = self.owner(call_id) or self
        self.child(call_id, owner).acp_update(update)
        return True

    def feed(self, event, session_id):
        kind = event.get("type")
        self.native_session = session_id
        if (call_id := event.get("parent_tool_use_id")) and kind in ("assistant", "stream_event", "user"):
            owner = self.owner(call_id) or self
            self.child(call_id, owner).feed({**event, "parent_tool_use_id": None, "session_id": None}, session_id)
            return
        if kind == "acp_update":
            update = event.get("update") or {}
            observed = event.get("session_id")
            if self.route_child_update(update, observed):
                return
            if observed and session_id and observed != session_id:
                return
            self.acp_update(update)
            return
        observed = event.get("session_id")
        if observed and observed != session_id:
            self.session_mismatch = True
            return
        if kind == "acp_permission_refusal":
            self.acp_text = None
            call = event.get("toolCall") or {}
            item = self.items.get(call.get("toolCallId")) or {}
            tool = permission_tool(item.get("tool"), call.get("name"), call.get("title"), call.get("kind"))
            state = "refused" if event["rejected"] else "cancelled"
            self.put({"id": "permission-notice", "type": "permissionNotice", "notice": {
                "tool": tool, "state": state, "message": f"Grok's background permission request for {tool} was {state}."
            }})
        elif kind == "acp_interjection":
            self.acp_text = None
            identity = event.get("id") or f"interjection-{len(self.items)}"
            self.put({"id": identity, "type": "userMessage", "content": [{"type": "text", "text": event["text"]}]})
        elif kind == "system" and event.get("subtype") == "init":
            self.initialized = observed == session_id
            self.inventory.update({key: event[key] for key in ("model", "skills", "tools", "mcp_servers", "context_window", "reasoning_effort") if key in event})
        elif kind == "system" and event.get("subtype") == "compact_boundary":
            identity = event.get("uuid") or f"compaction-{len(self.items)}"
            self.put({"id": identity, "type": "contextCompaction"})
        elif kind == "stream_event":
            self.partial(event["event"])
        elif kind == "assistant":
            message = event["message"]
            self.observe_usage(message)
            for index, block in enumerate(message.get("content", [])):
                self.block(block, index)
                if block["type"] == "text" and message.get("stop_reason") == "end_turn":
                    item = self.items[f"message-{self.message}-{index}"]
                    self.put({**item, "phase": "final_answer"})
            self.finish_message()
        elif kind == "user":
            for block in event["message"].get("content", []):
                if block.get("type") == "tool_result":
                    self.complete_tool(block)
        elif kind == "result":
            self.result = event
            self.observe_result_usage(event)
            final = [item for item in self.items.values() if item.get("phase") == "final_answer"]
            if not event.get("is_error") and event.get("result") and not final:
                text = event["result"]
                previous = next((item for item in reversed(self.items.values()) if item.get("text") == text), None)
                self.put({**previous, "phase": "final_answer"} if previous else
                         {"id": "result", "type": "agentMessage", "text": text, "phase": "final_answer"})

    def finish(self, status):
        self.status_dirty = self.status != status
        self.status = status
        for child in self.children.values():
            if child.status == "inProgress":
                child.finish(status)
        for item in tuple(self.items.values()):
            if item.get("status") == "inProgress":
                self.put({**item, "status": "interrupted" if status == "interrupted" else "failed"})
