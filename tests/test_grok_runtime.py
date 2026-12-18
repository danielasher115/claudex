from codex_sessions.grok import merge_runtime, project_runtime
from codex_sessions.grok_events import GrokEvents
from codex_sessions.session_details import _mcp_row, _runtime_row


REPORT = {
    "mcpServers": [
        {"name": "github", "transport": "stdio", "source": {"type": "configToml"}},
        {"name": "claudex", "transport": "stdio", "source": {"type": "project"}},
    ],
    "plugins": [
        {"name": "impeccable", "enabled": True, "scope": "user", "path": "/plugins/impeccable", "trusted": True,
         "provides": {"skills": 1, "agents": 5}},
        {"name": "aws", "enabled": False, "scope": "user"},
    ],
    "skills": [
        {"name": "review", "description": "Read the diff.", "source": {"type": "user", "path": "/skills/review/SKILL.md"},
         "userInvocable": True},
    ],
    "agents": [
        {"name": "general-purpose", "description": "Multi-step work.", "source": {"type": "builtin"}},
    ],
}


def test_inspect_report_fills_mcp_plugins_skills_and_agents():
    runtime = project_runtime(REPORT, session_plugins=({"name": "session-only", "path": "/plugins/session"},),
                              mcp_denied=("claudex",))
    github, bridge = runtime["mcp_servers"]
    assert github["status"] == "stdio" and github["enabled"] is True and github["tools"] == []
    assert bridge["status"] == "denied" and bridge["enabled"] is False
    assert runtime["plugins"][0]["skills"] == 1
    assert runtime["plugins"][1]["enabled"] is False
    assert runtime["plugins"][2] == {"name": "session-only", "enabled": True, "scope": "session", "path": "/plugins/session"}
    assert runtime["skills"][0]["path"] == "/skills/review/SKILL.md"
    assert runtime["agents"][0]["scope"] == "builtin"
    assert _mcp_row(github)["runtime_status"] == "stdio"
    assert _runtime_row(runtime["plugins"][1])["enabled"] is False


def test_refresh_keeps_tools_the_session_already_used():
    stored = {"model": "grok-4.7", "mcp_servers": [{"name": "github", "status": "used", "enabled": True, "tools": ["get_file_contents"]}]}
    merged = merge_runtime(stored, project_runtime(REPORT, mcp_denied=("claudex",)))
    github = next(server for server in merged["mcp_servers"] if server["name"] == "github")
    assert github["tools"] == ["get_file_contents"] and github["status"] == "used"
    assert merged["model"] == "grok-4.7"
    events = GrokEvents("work")
    events.inventory = merged
    events.observe_tool("create_issue", "github")
    assert events.inventory["mcp_servers"][0]["tools"] == ["get_file_contents", "create_issue"]
