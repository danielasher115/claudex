import asyncio

import pytest

from codex_sessions.launch_selection import child_selection, select_context, validate_selection
from codex_sessions.worker_policy import apply_codex_selection, isolated_config


def test_partial_handoff_filters_caller_context_and_transcript():
    context = {
        "instructions": [{"source": "/project/AGENTS.md"}, {"source": "/home/other.md"},
                         {"source": "/snapshot", "kind": "caller-history-reference"}],
        "memories": [{"source": "MEMORY.md"}],
        "skills": [{"name": "review"}, {"name": "other"}, {"name": "review", "plugin": "off"}],
        "settings": {"enabledPlugins": {"off": True, "wanted": True}},
        "caller": {"session_id": "thread", "transcript_path": "/original"},
        "conversation": {"message_count": 2},
    }
    policy = {"instructions": ["AGENTS.md"], "memories": False, "skills": ["review"], "plugins": ["wanted"],
              "conversation": False}
    result = select_context(context, validate_selection(policy))
    assert [doc["source"] for doc in result["instructions"]] == ["/project/AGENTS.md"]
    assert result["skills"] == [{"name": "review"}]
    assert result["memories"] == [] and "conversation" not in result
    assert result["caller"] == {"session_id": "thread"}
    assert result["settings"]["enabledPlugins"] == {"wanted": True}
    assert "conversation" in context
    with pytest.raises(ValueError, match="cannot broaden"):
        child_selection({"mcps": ["allowed"]}, {"mcps": True})


def test_codex_applies_narrow_scope_to_native_inventories():
    class Rpc:
        async def call(self, method, params):
            if method == "skills/list":
                return {"data": [{"skills": [{"path": "/user/review/SKILL.md", "name": "review"},
                                            {"path": "/user/other/SKILL.md", "name": "other"}]}]}
            assert method == "plugin/list"
            return {"marketplaces": [{"name": "local", "plugins": [{"id": "superpowers@local", "name": "superpowers"}]}]}

    config = isolated_config({"github": {}, "other": {}}, {}, ["github"])
    asyncio.run(apply_codex_selection(Rpc(), "/repo", {}, config, {"skills": ["review"], "plugins": False}))
    assert config["mcp_servers"] == {"other": {"enabled": False}}
    assert config["plugins"] == {"superpowers@local": {"enabled": False}}
    assert config["skills"]["config"] == [{"path": "/user/other/SKILL.md", "enabled": False}]
