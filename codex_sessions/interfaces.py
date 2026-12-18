"""The MCP and native worker tool contracts."""

from .launch_selection import selection_schema
from .output import OBSERVATIONS, SELECTABLE_FIELDS

PROPERTIES = {
    "prompt": {"type": "string", "description": "The complete task for the agent."},
    "provider": {"type": "string", "enum": ["codex", "grok"], "description": "Defaults to Codex. Choose grok to use the native Grok CLI with its own auth and persisted conversations."},
    "name": {"type": "string"}, "cwd": {"type": "string"}, "model": {"type": "string", "description": "Use a family name from models_list, such as astra, sol, luna or terra. It selects the latest advertised model in that family. Use an exact versioned ID only if the user asks for a specific version. Omit for the runtime default. With provider=grok, use grok for the Grok CLI default or pass a specific native Grok model ID."},
    "permission_mode": {"type": "string", "enum": ["dontAsk", "auto"], "description": "Grok only. Auto selects native Auto Review for shell and MCP tools; the sandbox and native policies still apply. Omit for allowlisted tools."},
    "relay_permissions": {"type": "boolean", "description": "Grok only. Hold native one-time approval requests for the parent to review with agents_wait and agents_respond_permission."},
    "sandbox": {"type": "string", "enum": ["read-only", "workspace-write", "danger-full-access"]},
    "approval-policy": {"type": "string"}, "developer-instructions": {"type": "string"}, "base-instructions": {"type": "string"},
    "config": {"type": "object"}, "effort": {"type": "string", "description": "Defaults to high. The Astra Fable/Opus and Sol Opus/Sonnet role comparisons assume the highest supported effort from models_list. Use an advertised native effort when overriding; children inherit an explicit parent effort."}, "output_schema": {"type": "object"},
    "attachments": {"type": "array", "items": {"type": "string"}, "description": "Artifact IDs returned by artifacts_put; all are supplied before generation."},
    "files": {"type": "array", "items": {"type": "string"}, "description": "MCP/CLI only: local file paths to upload and prepare."},
    "parent_id": {"type": "string"}, "request_id": {"type": "string", "description": "UUID used to deduplicate a retried request."},
    "inherit_context": {"type": "boolean", "default": True, "description": "Default true. Codex is not a native Claude subagent: it does not automatically receive Claude's conversation, decisions, rules, memories or skills. Omit this field for ordinary delegation. A task brief, plan, second opinion or request for fresh eyes still uses inheritance. Set false only for a deliberately isolated launch without the Claude handoff. Children inherit this choice."},
    "inherit": selection_schema(),
    "context": {"type": "object", "description": "Caller context export: instructions/memories source+text arrays, skills, settings, caller identity and a digest-checked public transcript reference for on-demand lookup. The installed Claude hook fills this automatically without preloading prior history. Explicit inline conversation messages are also supported."},
    "session_summary": {"type": "string", "description": "Optional extra handoff; a brief or plan does not replace inheritance of Claude's rules, memories, skills and decisions. Keep inherit_context enabled for ordinary delegation. Without the hook, supply current goals, decisions and constraints here."},
    "limits": {"type": "object", "properties": {"max_children": {"type": "integer", "minimum": 0, "maximum": 32}, "max_depth": {"type": "integer", "minimum": 0, "maximum": 8}}, "additionalProperties": False},
}

SEND_MODE = {"type": "string", "enum": ["steer", "queue"], "description": "Steer is the normal choice: submit guidance now to the active run without stopping it; Codex reads it at an input boundary. Queue waits until the current work finishes, then starts a follow-up iteration, which may be a long wait. Omit mode to steer active work or start an iteration when idle. Explicit steer requires a live turn with steering support. Grok uses native steering when available; otherwise follow-ups wait for current work to finish."}
SEND_TARGET = {"type": "string", "description": "Optional exact active turn to steer. If omitted, the bridge binds the current active turn. A stale target is rejected without queueing or retargeting."}


def tools(native=False):
    launch = {k: v for k, v in PROPERTIES.items() if not native or k != "files"}
    thread = {"thread_id": {"type": "string"}}
    operations = [
        ("protocol_guide", "Read the bundled Claudex skill before using this gateway: launch, model selection, attachments, context inheritance, list/attach recovery, steer versus queue, waiting, exact-task cancellation and group Stop.", {}, []),
        ("models_list", "List local runtime options plus Codex model families and efforts. Use provider=grok for the Grok CLI option and its installation status.", {"refresh": {"type": "boolean"}, "provider": {"type": "string", "enum": ["codex", "grok"]}}, []),
        ("agents_launch", "Launch an asynchronous Codex or Grok agent with a persistent thread_id. External callers can set parent_id to inherit attachments and sandbox constraints. Workers use their runtime for subagents.", launch, ["prompt"]),
        ("agents_send", "Recommended: submit guidance to the current run without stopping the agent. Steering is the active default. mode=queue holds the message until current work finishes, then starts a follow-up iteration; it may wait a long time. Idle agents start a new iteration. Grok steers when the turn supports it. Attach artifact IDs or files.", {**thread, "text": {"type": "string"}, "mode": SEND_MODE, "expected_turn_id": SEND_TARGET, "attachments": PROPERTIES["attachments"], **({} if native else {"files": PROPERTIES["files"]}), "request_id": PROPERTIES["request_id"]}, ["thread_id", "text"]),
        ("agents_steer", "Send an existing queued message to the active turn now, preserving its message_id, attachments and original task handle. Read agents_status for active_turn_id and supply it as expected_turn_id. Does not create or resend a message.", {**thread, "message_id": {"type": "string"}, "expected_turn_id": {"type": "string"}}, ["thread_id", "message_id", "expected_turn_id"]),
        ("agents_status", "Inspect runtime, queued-message receipts and children with compact inheritance counts. Use fields to select exact data or detail=full for inventories and message bodies.", thread, ["thread_id"]),
        ("agents_attach", "Recover an existing same-home thread after caller disconnect: inspect current/root turns, durable task handles, children, context report, send availability and dashboard URL. Does not start/resume a turn, adopt native threads, replace context or reparent children.", thread, ["thread_id"]),
        ("agents_wait", "Wait up to 60 seconds for an exact message_id/turn_id or the latest submitted task. Returns compact queued/running state or the complete final report. Prefer waiting on saved handles over repeated list/status polling. Bulky details are opt-in.", {**thread, "turn_id": {"type": "string"}, "message_id": {"type": "string"}, "timeout_seconds": {"type": "number", "minimum": 0, "maximum": 60}}, ["thread_id"]),
        ("agents_result", "Get the complete final report, changed-file metadata, attachments and child references. Optionally target message_id or turn_id. Command strings, patches and source inventories require fields or detail=full.", {**thread, "turn_id": {"type": "string"}, "message_id": {"type": "string"}}, ["thread_id"]),
        ("agents_stop", "Interrupt the agent and, by default, all its gateway descendants. Removes queued follow-ups.", {**thread, "include_children": {"type": "boolean"}}, ["thread_id"]),
        ("agents_children", "List the full gateway delegation tree below an agent.", thread, ["thread_id"]),
        ("agents_list", "List compact local agents newest first by creation time, then thread_id descending. Defaults to live active/idle/starting agents, excluding archived sessions. Use history filters and next_cursor for older pages; retain returned handles for monitoring.",
         {"filter": {"type": "string", "enum": ["live", "saved", "archived", "all"], "default": "live"},
          "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
          "cursor": {"type": "string", "minLength": 1, "maxLength": 4096, "description": "Opaque next_cursor from the previous page; keep the same filter."}}, []),
        ("artifacts_put", "Prepare an image, document, source file or transcript summary. Documents are extracted fully; unreadable inputs fail before launch.", {"name": {"type": "string"}, "data": {"type": "string", "description": "Base64 file data"}, **({} if native else {"path": {"type": "string", "description": "Local source file path; read by this MCP/CLI process"}}), "kind": {"type": "string", "enum": ["document", "image", "transcript", "reference"]}, "summary": {"type": "string", "description": "An explicit transcript summary to supply with the full text."}}, ["name", "data"] if native else []),
        ("artifacts_get", "Inspect an artifact's preparation status, SHA-256, page count and character count.", {"artifact_id": {"type": "string"}}, ["artifact_id"]),
    ]
    result = [{"name": name, "description": description, "inputSchema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False}} for name, description, properties, required in operations]
    if not native:
        result.append({"name": "account_usage", "description": "Read the local Codex and Grok plan quotas and reset times. Optionally select one provider. Read-only.",
                       "inputSchema": {"type": "object", "properties": {"provider": {"type": "string", "enum": ["codex", "grok"]},
                           "refresh": {"type": "boolean"}}, "additionalProperties": False}})
        result.append({"name": "agents_set_model",
                       "description": "Save a model, effort, or Grok permission mode for the next Claudex turn on this thread. The active turn continues. Change model or effort only when requested or clearly preferable to a fresh session, since the change can incur a new cache write.",
                       "inputSchema": {"type": "object", "properties": {**thread, "model": PROPERTIES["model"],
                           "effort": {"type": "string", "description": "A reasoning effort advertised for this model by models_list."},
                           "relay_permissions": PROPERTIES["relay_permissions"],
                           "permission_mode": {"type": "string", "enum": ["dontAsk", "auto"],
                                               "description": "Grok only. Save the approval policy for subsequent turns without changing model or effort."}},
                           "required": ["thread_id"], "additionalProperties": False}})
        result.append({"name": "agents_respond_permission",
                       "description": "Answer a live Grok permission request once. Inspect its exact action first. Approve only within the user's authority. A denial or timeout leaves Grok free to continue with permitted actions.",
                       "inputSchema": {"type": "object", "properties": {**thread, "turn_id": {"type": "string"},
                           "request_id": {"type": "string"}, "decision": {"type": "string", "enum": ["allow_once", "reject_once"]}},
                           "required": ["thread_id", "turn_id", "request_id", "decision"], "additionalProperties": False}})
        result.append({"name": "agents_cancel", "description": "Cancel only the exact original turn_id or queued message_id. Does not stop newer work or clear other queued messages. Use agents_stop for a whole agent/group.",
                       "inputSchema": {"type": "object", "properties": {**thread, "turn_id": {"type": "string"}, "message_id": {"type": "string"}}, "required": ["thread_id"], "additionalProperties": False}})
        result.append({"name": "agents_transcript", "description": "Read a page of recorded agent history. Pass next_cursor as cursor to load older turns.",
                       "inputSchema": {"type": "object", "properties": {**thread, "cursor": {"type": "string"}}, "required": ["thread_id"], "additionalProperties": False}})
    reads = {"account_usage", "protocol_guide", "models_list", "agents_status", "agents_attach", "agents_wait", "agents_result", "agents_children", "agents_list", "agents_transcript", "artifacts_get"}
    for tool in result:
        if tool["name"].replace("_", ".", 1) in OBSERVATIONS:
            tool["inputSchema"]["properties"].update({
                "detail": {"type": "string", "enum": ["summary", "full"], "default": "summary", "description": "Summary omits bulky inventories, queued-message text, commands and patches without truncating final reports. Full retrieves all details."},
                "fields": {"type": "array", "maxItems": 32, "items": {"type": "string", "enum": sorted(SELECTABLE_FIELDS)}, "description": "Return exact full values for selected fields, plus identity/status/error handles. Overrides detail; [] returns handles only."},
            })
        if not native:
            tool["annotations"] = {"readOnlyHint": tool["name"] in reads, "idempotentHint": tool["name"] in reads}
            if tool["name"] != "agents_children":
                tool["outputSchema"] = {"type": "object", "additionalProperties": True}
    return result
