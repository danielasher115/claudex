"""Project Grok's Messages stream into the dashboard conversation item format."""
import json


def tool_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(part["text"] for part in value if part.get("type") == "text")
    return json.dumps(value, ensure_ascii=False)


class GrokEvents:
    def __init__(self, user_text):
        self.items = {"user": {"id": "user", "type": "userMessage", "content": [{"type": "text", "text": user_text}]}}
        self.dirty = dict.fromkeys(self.items)
        self.message = 0
        self.result = None
        self.inventory = {}
        self.initialized = False
        self.session_mismatch = False

    def put(self, item):
        self.items[item["id"]] = item
        self.dirty[item["id"]] = None

    def block(self, block, index):
        kind = block.get("type")
        identity = f"message-{self.message}-{index}"
        if kind == "text":
            self.put({"id": identity, "type": "agentMessage", "text": block.get("text", ""), "phase": "commentary"})
        elif kind == "thinking":
            self.put({"id": identity, "type": "reasoning", "summary": [], "content": [block.get("thinking", "")]})
        elif kind in ("tool_use", "server_tool_use"):
            name = block["name"]
            arguments = block.get("input", {})
            item = {"id": block["id"], "type": "dynamicToolCall", "tool": name, "arguments": arguments, "status": "inProgress"}
            if name in ("Bash", "run_terminal_cmd"):
                item.update(type="commandExecution", command=arguments.get("command", name), aggregatedOutput="")
            elif "__" in name:
                item.update(type="mcpToolCall", server=name.split("__", 1)[0])
            self.put({**item, **{key: value for key, value in self.items.get(item["id"], {}).items()
                                if key in ("result", "status", "contentItems")}})

    def partial(self, event):
        index = event.get("index", 0)
        if event.get("type") == "content_block_start":
            self.block(event["content_block"], index)
        elif event.get("type") == "content_block_delta":
            delta = event["delta"]
            item = self.items.get(f"message-{self.message}-{index}")
            if item and delta.get("type") == "text_delta" and item["type"] == "agentMessage":
                self.put({**item, "text": item["text"] + delta.get("text", "")})
            elif item and delta.get("type") == "thinking_delta" and item["type"] == "reasoning":
                self.put({**item, "content": [item["content"][0] + delta.get("thinking", "")]})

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
        path = item.get("arguments", {}).get("path") or item.get("arguments", {}).get("file_path")
        if (not failed and isinstance(path, str) and item.get("tool") in ("Read", "read_file")
                and isinstance(content, list) and any(part.get("type") == "image" for part in content)
                and path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"))):
            self.put({"id": item["id"] + "-image", "type": "imageView", "path": path})

    def feed(self, event, session_id):
        observed = event.get("session_id")
        if observed and observed != session_id:
            self.session_mismatch = True
            return
        kind = event.get("type")
        if event.get("parent_tool_use_id") and kind in ("assistant", "stream_event"):
            return
        if kind == "system" and event.get("subtype") == "init":
            self.initialized = observed == session_id
            self.inventory = {key: event[key] for key in ("model", "skills", "tools", "mcp_servers") if key in event}
        elif kind == "stream_event":
            self.partial(event["event"])
        elif kind == "assistant":
            message = event["message"]
            for index, block in enumerate(message.get("content", [])):
                self.block(block, index)
                if block["type"] == "text" and message.get("stop_reason") == "end_turn":
                    item = self.items[f"message-{self.message}-{index}"]
                    self.put({**item, "phase": "final_answer"})
            self.message += 1
        elif kind == "user":
            for block in event["message"].get("content", []):
                if block.get("type") == "tool_result":
                    self.tool_result(block)
        elif kind == "result":
            self.result = event
            final = [item for item in self.items.values() if item.get("phase") == "final_answer"]
            if not event.get("is_error") and event.get("result") and not final:
                text = event["result"]
                previous = next((item for item in reversed(self.items.values()) if item.get("text") == text), None)
                self.put({**previous, "phase": "final_answer"} if previous else
                         {"id": "result", "type": "agentMessage", "text": text, "phase": "final_answer"})

    def finish(self, status):
        for item in tuple(self.items.values()):
            if item.get("status") == "inProgress":
                self.put({**item, "status": "interrupted" if status == "interrupted" else "failed"})
