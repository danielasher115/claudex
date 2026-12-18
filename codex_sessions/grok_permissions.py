"""Hold one-time permission requests only for the lifetime of a live Grok prompt."""

import asyncio
import time
import uuid

TIMEOUT = 120
CHOICES = {"allow_once", "reject_once"}


class GrokPermissions:
    def __init__(self):
        self.pending = {}
        self.tool_calls = {}

    def observe(self, update):
        identity = update.get("toolCallId")
        if not isinstance(identity, str):
            return
        if update.get("status") in ("completed", "failed"):
            self.tool_calls.pop(identity, None)
        else:
            call = self.tool_calls.setdefault(identity, {})
            call.update({key: update[key] for key in ("name", "title", "kind", "rawInput", "locations")
                         if update.get(key) is not None})
            if len(self.tool_calls) > 32:
                self.tool_calls.pop(next(iter(self.tool_calls)))

    def describe(self, call):
        identity = call.get("toolCallId")
        detail = dict(self.tool_calls.get(identity, {})) if isinstance(identity, str) else {}
        detail.update({key: call[key] for key in ("name", "title", "kind", "rawInput", "locations")
                       if call.get(key) is not None})
        return detail

    def requests(self):
        return [request for request, answer in self.pending.values() if not answer.done()]

    async def ask(self, detail, options):
        if len(self.pending) >= 8:
            return "reject_once"
        request_id = str(uuid.uuid4())
        request = {"request_id": request_id, "action": detail, "choices": options, "expires_at": time.time() + TIMEOUT}
        answer = asyncio.get_running_loop().create_future()
        self.pending[request_id] = (request, answer)
        try:
            return await asyncio.wait_for(answer, TIMEOUT)
        except TimeoutError:
            return "reject_once"
        finally:
            self.pending.pop(request_id, None)

    def answer(self, request_id, decision):
        pending = self.pending.get(request_id) if isinstance(request_id, str) else None
        if not pending or pending[1].done():
            raise ValueError("No pending Grok permission request matches this ID.")
        request, answer = pending
        if decision not in request["choices"]:
            raise ValueError("Choose one of the options offered by this Grok permission request.")
        answer.set_result(decision)
