import asyncio
import json

from test_mcp_tasks import THREAD, TURN, Gateway

from codex_sessions.interfaces import tools
from codex_sessions.mcp import TASKS, VERSION, Bridge


def request(method, params=None, *, modern=True, task_support=True):
    params = dict(params or {})
    if modern:
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": VERSION,
                           "io.modelcontextprotocol/clientCapabilities": {"extensions": {TASKS: {}} if task_support else {}}}
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def test_discovery_and_capability_are_per_request_and_empty_extension_opts_in():
    async def check():
        gateway = Gateway()
        bridge = Bridge(gateway)
        discovery = (await bridge.handle(request("server/discover")))["result"]
        assert discovery["supportedVersions"] == [VERSION]
        assert discovery["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "claudex"
        assert TASKS in discovery["capabilities"]["extensions"]
        native = (await bridge.handle(request("tools/call", {"name": "agents_launch", "arguments": {"prompt": "Work"}})))["result"]
        assert native["resultType"] == "task"
        fetched = (await bridge.handle(request("tasks/get", {"taskId": native["taskId"]})))["result"]
        assert fetched["status"] == "working"
        await bridge.handle(request("tasks/cancel", {"taskId": native["taskId"]}))
        legacy = (await bridge.handle(request("tools/call", {"name": "agents_launch", "arguments": {"prompt": "Work"}}, modern=False)))["result"]
        assert "resultType" not in legacy
        assert legacy["structuredContent"]["thread_id"] == THREAD
        plain = (await bridge.handle(request("tools/call", {"name": "agents_launch", "arguments": {"prompt": "Work"}}, task_support=False)))["result"]
        assert plain["resultType"] == "complete"
        assert plain["structuredContent"]["thread_id"] == THREAD
        assert (await bridge.handle(request("tools/list")))["result"]["tools"]
        old = request("tools/list")
        old["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] = "future"
        assert (await bridge.handle(old))["error"]["code"] == -32022
    asyncio.run(check())


def test_legacy_initialization_uses_claudex_and_old_tool_names_are_rejected():
    async def check():
        gateway = Gateway()
        bridge = Bridge(gateway)
        initialized = (await bridge.handle(request("initialize", {"protocolVersion": "2025-11-25"}, modern=False)))["result"]
        assert initialized["protocolVersion"] == "2025-11-25"
        assert initialized["serverInfo"]["name"] == "claudex"
        assert "use a family name such as astra, sol" in initialized["instructions"]
        assert "only if the user asks for a specific version" in initialized["instructions"]
        assert initialized["capabilities"] == {"tools": {}, "resources": {}}
        for name in ("codex", "codex-reply"):
            result = (await bridge.handle(request("tools/call", {"name": name, "arguments": {"prompt": "Work"}}, modern=False)))["result"]
            assert result["isError"]
            assert result["structuredContent"] == {"error": "Unknown tool"}
            assert "resultType" not in result
        assert gateway.calls == []
    asyncio.run(check())


def test_mcp_launch_resolves_family_names_and_preserves_version_pins(tmp_path):
    from test_protocol import AgentRuntime, service

    async def check():
        class Runtime(AgentRuntime):
            async def call(self, method, params=None):
                result = await super().call(method, params)
                if method == "model/list":
                    result["data"].append({**result["data"][0], "id": "gpt-6.3-astra", "model": "gpt-6.3-astra"})
                return result

        gateway = service(tmp_path)
        gateway.rpc = Runtime()
        bridge = Bridge(gateway.protocol.dispatch)

        async def tool(name, arguments):
            response = await bridge.handle(request("tools/call", {"name": name, "arguments": arguments}, modern=False))
            result = response["result"]
            assert not result.get("isError")
            return result["structuredContent"]

        catalog = await tool("models_list", {})
        assert catalog["model_aliases"]["astra"] == "gpt-6.3-astra"
        for model, resolved in (("astra", "gpt-6.3-astra"), ("gpt-6-astra", "gpt-6-astra")):
            receipt = await tool("agents_launch", {
                "prompt": "Return an implementation summary", "cwd": str(tmp_path), "inherit_context": False, "model": model,
            })
            assert receipt["requested_model"] == model
            assert receipt["model"] == resolved == gateway.rpc.launched[-1]["model"]
            recorded = json.loads(gateway.protocol.agent(receipt["thread_id"])["request_json"])
            assert recorded["requested_model"] == model and recorded["model"] == resolved

    asyncio.run(check())


def test_shared_tools_preserved_and_transcript_is_not_a_new_privileged_native_tool():
    names = {t["name"] for t in tools()}
    assert {"agents_launch", "agents_send", "agents_children", "models_list", "artifacts_put", "agents_transcript"} <= names
    assert names.isdisjoint({"codex", "codex-reply"})
    assert "agents_transcript" not in {t["name"] for t in tools(native=True)}


def test_bundled_skill_can_be_discovered_and_read_without_opening_arbitrary_paths():
    from codex_sessions.guide import SKILL_URI, read_skill
    async def check():
        bridge = Bridge(Gateway())
        listed = (await bridge.handle(request("resources/list", modern=False)))["result"]
        assert SKILL_URI == "claudex://skills/claudex"
        assert listed["resources"][0]["uri"] == SKILL_URI
        assert listed["resources"][0]["name"] == "claudex"
        loaded = (await bridge.handle(request("resources/read", {"uri": SKILL_URI}, modern=False)))["result"]
        assert loaded["contents"][0]["text"] == read_skill()
        rejected = await bridge.handle(request("resources/read", {"uri": "file:///etc/passwd"}, modern=False))
        assert rejected["error"]["code"] == -32602
    asyncio.run(check())


def test_modern_completion_contains_a_complete_tool_result():
    async def check():
        gateway = Gateway()
        bridge = Bridge(gateway)
        task = (await bridge.handle(request("tools/call", {"name": "agents_launch", "arguments": {"prompt": "Work"}})))["result"]
        gateway.active = None
        gateway.results[TURN] = {"status": "completed", "report": "Done"}
        done = (await bridge.handle(request("tasks/get", {"taskId": task["taskId"]})))["result"]
        assert done["resultType"] == "complete"
        assert done["result"]["resultType"] == "complete"
        assert done["result"]["structuredContent"]["report"] == "Done"
    asyncio.run(check())
