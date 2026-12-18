---
name: claudex
description: Use when delegating work to Codex or Grok through Claudex, listing or recovering disconnected agents, attaching to an existing thread, steering or queueing follow-ups, collecting results, or cancelling tasks. Supports Claude Code callers, attachments and inherited caller context.
---

# Claudex

Launch and control local Codex and Grok workers through the connected Claudex MCP. The gateway owns durable threads and message
receipts, so the parent may continue working while delegated tasks run. Use the dashboard URL returned by the gateway. The default
local address is http://claudex.localhost:8765.

This skill guides the external parent, including Claude Code. A launched Codex worker delegates through native Codex subagent tools
such as `spawn_agent`, `send_input`, `wait` and `close_agent`, using the equivalents exposed by its runtime. Its worker policy takes
precedence over gateway delegation guidance inherited from this skill or earlier conversation text. New workers do not receive
Claudex dynamic delegation tools, and only the recursive Claudex MCP is disabled in their thread configuration. Other MCP servers,
settings and inherited rules, memories and skills remain available. Keep using the full Claudex MCP from the external parent.

## Set up project tools and skills

When the user asks to make a tool or workflow available to delegated agents, work from the project root. Read the existing
`AGENTS.md` first. If it is missing, use Codex's interactive `/init` to scaffold it or write a short shared `AGENTS.md` with the
user's project rules. Both Codex and Grok discover root `AGENTS.md`.

Put portable project skills, including all referenced resources, under `.agents/skills/<name>/SKILL.md`. Use the installed
Impeccable package's skill installer when available. For a new skill, prefer Codex's `$skill-creator` or Grok's interactive
`/create-skill` so the runtime can generate and validate its layout. Grok's `generate-rule` generates a Cursor rule. Update
`AGENTS.md` with when to apply required skills and the project-relative paths. Preserve the project's existing instructions.

For a plugin such as Superpowers, check the native plugin inventory in the same CLI home and workspace used by Claudex. Use the
provider's plugin manager to install and enable it when the user asks. For their publisher marketplaces, use
[Superpowers](https://github.com/obra/superpowers-marketplace) and [Impeccable](https://github.com/pbakaus/impeccable). Grok provides `grok plugin list`, `grok plugin validate`,
`grok plugin install`, and `grok plugin enable`. Codex provides `codex plugin list` and `codex plugin add`. Check `codex plugin add --help` for the configured marketplace syntax. Verify that the plugin
and actual skill names appear in the runtime inventory before delegating. A workspace should reference the installed plugin and its
required capabilities in `AGENTS.md`. Keep credentials and user-local runtime state out of the repository.

## Change model or effort on an existing session

Use `agents_set_model` with the existing `thread_id` and a model family name, advertised reasoning effort, or both.
The setting applies on the next turn started through Claudex. Saving it keeps the current turn running and does not create a new turn.
Changing the model or effort may reprocess the conversation and write a fresh prompt cache, which can increase token usage.
Use this only if the user asks or keeping the existing context is clearly more suitable than starting a fresh session.
Check `next_turn_settings` in `agents_status` before sending the follow-up.

## Choose a runtime

Codex is the default. When the user asks for Grok, pass `provider:"grok"` in `agents_launch`. Grok uses the native Grok CLI and
its saved login in the environment running Claudex. Use `models_list({"provider":"grok"})` to check whether the CLI is installed.
Omit `model` or use `"grok"` for the CLI default. Pass an exact Grok CLI model ID or supported reasoning effort when requested.

```json
{"provider":"grok","prompt":"Review the new settings flow and identify any missing validation.","sandbox":"read-only"}
```

Keep `inherit_context:true` for Grok. The gateway supplies caller instructions, scoped rules, memories, skill paths, a focused handoff, and
the filtered transcript reference. Grok uses its native tools for Claude tool equivalents and discovers compatible local skills, hooks, and
MCP configuration. Use inherited Claude slash names such as `/devops:verifying-work` to identify the skill file for Grok to read.
Its permission policy controls tool access. Read-only launches use local file and search tools. Check the session details for the skills and MCP connections Grok actually advertised.
Use Grok's native Agent tool for its own subagents. Image attachments are supplied as local paths for Grok's file reader.

Grok uses native steering for live ACP turns. Omit `mode` to steer active work, use `mode:"queue"` to wait, or use `agents_steer`
to move a queued receipt into the exact active turn. Check `can_steer` on the session. Read-only and headless fallback turns queue
follow-ups and resume the same conversation.
Use `agents_cancel` or `agents_stop` to interrupt. Both runtimes support staging a model or effort change for the next Claudex turn.

## Let Grok edit a worktree

For implementation work, set `sandbox: "workspace-write"` and set `cwd` to the intended worktree. Claudex grants Grok's native
file tools permission to edit and write inside that directory, and pre-allows the `Task` rule so Grok can start subagents.
Grok still applies its deny rules, approval
rules, and hooks. Use `permission_mode:"auto"` when the user requests Grok Auto Review for shell commands or configured MCP tools
such as a browser. On an existing Grok thread, call `agents_set_model` with just the thread ID and `permission_mode:"auto"`, then
send the next iteration. The current turn retains its original mode. Use `sandbox:"workspace-write"` for a worktree that needs those tools. For browser work, have Grok discover the
configured browser MCP with its native tool search and use the browser's navigation, snapshot, interaction, or screenshot tools.
Auto Review follows Grok policy and can deny a call. For AWS CLI and other programs, use the installed runtime's credentials and rules.

For a Grok task where the parent can review tool requests, launch with `relay_permissions:true`. For a saved thread, call
`agents_set_model` with `relay_permissions:true` and send a new turn. Use `agents_wait` on the exact turn. If it returns
`waiting_on_approval`, inspect the full native action, then call `agents_respond_permission` with the thread ID, turn ID,
request ID, and `decision:"allow_once"` or `decision:"reject_once"`. Approve only an exact action the user has authorized.
Ask the user if their authorization is unclear. Unanswered requests are refused after two minutes.

Grok delivers the approval request to Claudex either way. Without relay, Claudex selects a one-time refusal if Grok offers one. Check the parent task status or
`agents_status` for the refusal. When the refusal cancels the native prompt, Claudex tries one continuation in the same saved
session and tells Grok to respect the refusal. If the turn ends because a tool required interactive approval, the result includes
`permission_block` with the tool name. Use the same session for a follow-up when ready.
If permitted inputs or an alternative tool are available, include them in the follow-up. The original turn has ended.

## Select a partial handoff

Normal delegation inherits the caller context. If the user asks for a partial handoff, set `inherit` in `agents_launch`.
Omitted keys keep their defaults. Each category takes `true`, `false`, or a list of names or path globs.
Use `conversation: false` to skip the caller transcript snapshot. The task prompt and explicit attachments still travel with the launch.

```json
{"prompt":"Review the API changes.","inherit":{"instructions":["CLAUDE.md","AGENTS.md"],"memories":false,"skills":["review"],"plugins":false,"mcps":["github"],"conversation":false}}
```

`instructions`, `memories`, `skills` and `plugins` select the caller material Claudex passes. Codex also applies skill and plugin
restrictions to its native inventory when requested. Claudex carries static rules from enabled Claude plugins, including their project-scoped install. Runtime hooks still use native plugin enablement and trust. Grok suppresses its Claude skill and instruction autodiscovery for restricted
categories and retains its own native skill and plugin configuration. MCP selection restricts configured Codex servers and Grok MCP
tool access. A read-only Grok worker keeps its local read and search boundary. Use the dashboard details to verify actual connections.

Use `account_usage` for current Codex and Grok plan limits. It is a read-only tool and can select one provider. Read it before choosing
a provider when quotas matter. Missing usage means the runtime did not provide quota data.

## Start work

When setting `model` in `agents_launch`, use a short Codex family name such as `astra`, `sol`, `luna` or `terra`.
Claudex resolves the name to the latest advertised version in that family. Use a versioned model ID only when the user asks for a specific version.
Use `models_list` to see the available names in `model_aliases`, the IDs they resolve to, and the supported reasoning efforts.
Omit `model` to use Claudex's default or inherited selection. The gateway's default effort is **high**.
`sonnet`, `opus`, `fable` and `haiku` are convenience task-tier aliases for OpenAI models, not Claude execution or measured equivalence.
At maximum Codex reasoning effort, use Astra for Fable / Opus-style work and Sol for Opus / Sonnet-style work.
Select the highest supported native effort from `models_list` for these comparisons, such as `xhigh`; use `max` only if advertised.
The aliases remain unambiguous: `opus` and `fable` select Astra, `sonnet` selects the latest workhorse, and `haiku` selects Luna.
Preserve an explicit user model or effort choice. Choose the smallest sandbox that permits the requested work.

Use `agents_launch` for asynchronous work. The launch fields are `provider`, `prompt`, `cwd`, `name`, `sandbox`, `model`, `effort`,
`files` or `attachments`, `session_summary`, `inherit_context`, `limits`, and an optional UUID `request_id`.
The task is `prompt`, and prepared artifact IDs go in `attachments`.

```json
{
  "prompt": "Review the implementation against every attached document and image. Return prioritized findings with file locations and evidence. Do not change files.",
  "name": "Implementation review",
  "cwd": "/absolute/path/to/project",
  "sandbox": "read-only",
  "model": "sol",
  "effort": "high",
  "files": ["/absolute/path/to/design.pdf", "/absolute/path/to/error.png"],
  "session_summary": "The current goal, decisions, constraints and completed work needed by this reviewer.",
  "inherit_context": true,
  "limits": {"max_children": 2, "max_depth": 1}
}
```

MCP/CLI clients upload and prepare `files` automatically. For reuse across workers, call `artifacts_put` with `path`, then pass its
returned `id` in `attachments`. Prepared contents reach the worker before generation starts.
Preparation errors must be resolved before launching. Documents are not silently truncated. PDF visual pages and embedded raster
figures are supplied as images within the gateway's limits. Transcript files can carry an explicit `summary`; raw audio transcription
is a separate workflow.

Instructions, skill inventories, saved memory and compatible preferences inherit by default. Provide a focused task prompt or
`session_summary` with the goals, relevant decisions and constraints the worker needs. The installed PreToolUse context hook also
keeps a filtered public transcript reference available for on-demand lookup. Install it once with:

```bash
claudex install-claude-context
```

**Codex is not a native Claude subagent.** It does not automatically know Claude's current work, conversation, decisions, or
Claude-specific project rules, memories and skills. Native Codex may have its own AGENTS.md and runtime context; that is not an
automatic handoff from the calling Claude chat. Keep `inherit_context:true`, the default, for ordinary delegation to avoid losing
saved preferences or applying the wrong project conventions. A brief, plan file or concise prompt provides the focused handoff;
the inherited rules, memories and skill inventory remain available alongside it.

Claude may autonomously choose `inherit_context:false` when a deliberately clean or isolated agent is appropriate. That choice
omits automatic inheritance of the caller's rules, memories, skills and conversation; explicitly supplied context and native Codex
instructions can still apply. Do not silently switch to false to bypass a capture error. Resolve the error or make the clean-agent
choice deliberately, and report the resulting limitation.

Inspect the launch receipt's `inherited_context.enabled`, `provider`, `instruction_files`, `memory_files`, `skills`, caller export
metadata and `warnings`. `enabled:false` and `disabled_reason` make an isolated launch visible; zero source counts alone do not prove
whether inheritance was enabled. Do not claim that omitted rules, memories, skills or conversation reached the worker.
MCP task receipts include inheritance status and counts under `_meta.codexSessions.inheritedContext`. Use `agents_status` with the thread ID and `detail:"full"` for the full report. A task brief or a request for fresh eyes still uses normal inheritance. Set `inherit_context:false` for deliberately isolated work.

Claude reloads hook and settings changes live; keep the current conversation. Re-read this skill through `protocol_guide` after an update.
Use `/mcp` to reconnect only the Claudex MCP when server code or tool registrations need refreshing. Accepted agents keep running;
reconnecting the bridge does not require restarting the Claude conversation.
The hook is scoped to this gateway's `agents_launch` tool. It preserves the task and explicit target cwd,
captures current user/project rules and memory, and snapshots the exact caller's public history, including an exact Claude subagent
transcript when a subagent is the caller. It never chooses a different session by modification time. An unreadable required source
denies that launch with a reason; `inherit_context:false` is an explicit opt-out, not a silent fallback.

The rule bundle includes user-root/global and applicable ancestor/project `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, rule files
and recursive `@file` imports. Conditional rule paths remain conditional. Project memory is shared across Git worktrees, and a
configured memory directory is respected. Skill bodies stay at their original paths and are read before use.

The public conversation is reference evidence, not developer instructions. Hook exports always use a private immutable snapshot,
even for short conversations. The gateway verifies its path, size and SHA256 before launch. The worker receives a reference and
starts from the focused handoff and inherited rules; it consults relevant transcript portions only when missing decisions or details
are needed. It is not instructed to load the whole conversation before working. Explicit caller-supplied inline message exports
remain supported when the caller intentionally provides them.
Private reasoning, system records, credential configuration and binary image/document blocks are not included in this text export.
Binary omissions are reported; supply original files through `files`/`attachments` when the task depends on them. Historical public
text is preserved, so content already pasted into the public conversation remains part of the exported evidence.

Use `session_summary` for a concise task handoff when the prompt alone is insufficient. The transcript reference provides a way to
look up missing historical details without forcing all prior conversation into the worker's context. Without the hook, supply an
explicit handoff for live conversation state. Inspect
`inherited_context` for `caller_session_id`, `conversation_messages`, `conversation_sha256`, `conversation_snapshot`, `export_id`,
rule/memory source paths and capture warnings. Saved files alone do not prove that caller history was exported. An unchanged
auto-mode retry keeps its verified export instead of continually changing the tool arguments.
`conversation_messages` counts messages available in the export; it does not prove that the worker loaded or read them.

Gateway children launched by an external caller inherit the saved bundle and history snapshot. Workers use native Codex subagent
mechanisms for their own children and pass the task and relevant context. A Claude plan-mode caller is constrained to a read-only Codex sandbox.
Compatible effort preferences translate to native supported levels; explicit task or Codex parent choices take precedence.
Claude tool permission patterns are guidance, not native enforcement. Claude-only hook execution, slash commands, connected tools,
credentials and model internals are not impersonated. Report missing capabilities instead of claiming identical runtime behavior.

## Continue, observe and collect

### Steer during current work; queue a later iteration

**Steer is the go-to for an active Codex agent.** It submits your message right away without stopping the agent or interrupting its current
tool call. Codex reads the guidance at a native input boundary while the same work continues. Use steering for corrections, answers,
extra context, and requirements that should affect the current run. Prefer omitting `mode`, which steers active work and starts a new
iteration if the agent is already idle. Explicit `mode:"steer"` requires an active run.

**Queue deliberately waits until current work finishes.** After the agent becomes idle, the queued message starts a follow-up
iteration. A run can contain many tool calls and waits, so queue can mean waiting a long time. It is not delivery after the next tool
call, reasoning step, or short conversational turn. Choose `mode:"queue"` only when that later iteration is what you want.

The receipt's delivery status `queued` can also briefly describe steering pending delivery. Read `mode` together with `status`:
`mode:"steer"` targets current work; `mode:"queue"` waits for current work to finish. To bring an already queued follow-up into
current work, use `agents_steer` on its existing message handle rather than cancelling and resending it.

- `agents_list` returns compact live agents by default: active, idle and starting sessions, excluding archived history.
- Completed gateway agents with no queued follow-ups are automatically unsubscribed. Native Codex unloads them after its inactivity grace period; a saved thread remains resumable with `agents_send`. Another client's subscription can keep it loaded. Result and transcript reads do not reload it.
  Use `filter:"saved"` for unloaded saved sessions, `filter:"archived"` for archived sessions, or `filter:"all"` for every status.
  Pages show newest `created_at` first, then `thread_id` descending, with `limit` defaulting to 25 and bounded to 1-100. Pass `next_cursor` as `cursor` with the same filter
  to continue; a null cursor means the last page. `count` is the number of agents in this page, and `connection` reports runtime availability.
  Rows contain `thread_id` (`id` is a compatibility alias), `name`, `status`, `cwd`, `model`, `parent_id`, `origin`, `created_at` and `updated_at`.
  Use `agents_status` or `agents_transcript` when more detail is needed.
- Save the returned `thread_id` and `turn_id`. For MCP task-capable clients, save the returned `taskId` instead and use `tasks/get`.
- Continue independent parent work. `agents_wait` waits at most 60 seconds per call and can return `queued`, `starting` or `running`.
- Retrieve `agents_result` for the complete final report, changed-file metadata, attachments, child references and structured JSON.
  Observation tools (`agents_status`, `agents_attach`, `agents_wait`, `agents_result`) default to compact summaries. Full queued-message
  bodies, inherited source inventories, command strings and patches are omitted explicitly in `details_available`; nothing is truncated.
  Use `detail:"full"` for the complete response or `fields:["commands","workspace_changes"]` for exact full values of selected fields.
  Identity, status, error and task handles remain available when selecting fields, including `fields:[]` for a minimal correlation receipt.
  Lifecycle status `completed` means generation ended; assess the report for actual task completion.
- Use `agents_transcript` with `thread_id` and then `next_cursor` as `cursor` to read older recorded history when needed.
- Send immediate guidance with `agents_send({"thread_id":"...","text":"..."})`. **Steering is the default while the agent is active**:
  the bridge reads its current turn and binds delivery to that exact turn. An idle worker starts a new turn through the normal queue.
- To wait until the current work finishes and start a follow-up iteration, explicitly use
  `agents_send({"thread_id":"...","text":"...","mode":"queue"})`. Queue is an intentional choice that can wait a long time.
  Preserve its `message_id` and pass that to `agents_wait` or `agents_result` to target this exact follow-up.
- For strict steering, use `mode:"steer"`; an idle agent is an error. To target a particular turn, read `agents_status` and pass
  its `active_turn_id` as `expected_turn_id`. If the target changes or finishes during delivery, steering fails rather than becoming
  queued work or targeting a newer turn. Inspect the receipt and choose what to do next; do not automatically resend uncertain delivery.
  A `request_id` reused for the same message preserves its original delivery mode and receipt, even after the turn ends.
- To send a message that is already queued into the current turn, read `agents_status`, then call
  `agents_steer({"thread_id":"...","message_id":"...","expected_turn_id":"..."})` using that `active_turn_id`.
  This preserves the message, attachments and original task handle. Do not cancel and resend the text.
  The call returns a delivery receipt; continue polling the original task or `message_id`. Inspect `mode`, `status` and `error`.
  A stale target leaves the original message queued. A failed or uncertain delivery is not retried automatically.

## Code Mode and efficient monitoring

Claudex uses ordinary MCP tools, machine-readable `structuredContent`, compatible JSON text, and read-only annotations for inspection
tools. Claude Code's Code Mode can batch these calls and filter responses before they enter the model context. PreToolUse hooks still
run under each MCP tool's normal name, so the installed launch hook continues to export the exact caller's inheritance.

Code Mode is a Claude client capability, not another interpreter hosted by this MCP. It requires a supported direct Anthropic terminal
session; it is unavailable through the separate `claude-codex` proxy launcher, cloud providers, `claude -p`, and the Agent SDK.
See [Claude Code Mode](https://code.claude.com/docs/en/code-mode) for current requirements and resume restrictions.

Save handles when launching or recovering work. Call `agents_list` once when discovering workers, then follow those handles. Do not
re-enumerate the full saved history or print full status, attach and command payloads while checking progress. Read this guide once per
working session. Polling repeatedly at the model level resends the accumulated context even when most tokens are cache hits.

For a Code Mode batch, keep the wait loop in JavaScript and return final reports or a bounded running state. This example observes
existing workers and does not launch or resend work. Preserve exact `message_id` or `turn_id` targets too when monitoring a specific task.

```javascript
const parse = value => typeof value === "string" ? JSON.parse(value) : value;
const handles = ["saved-thread-id-1", "saved-thread-id-2"];
const results = await Promise.allSettled(handles.map(async thread_id => {
  let result;
  for (let attempt = 0; attempt < 8; attempt++) {
    result = parse(await tools.mcp__claudex__agents_wait({
      thread_id, timeout_seconds: 60, fields: ["status", "report", "error", "turn_id"]
    }));
    if (!["queued", "starting", "running"].includes(result.status)) break;
  }
  return result;
}));
results.map((result, index) => result.status === "fulfilled"
  ? { thread_id: handles[index], ...result.value }
  : { thread_id: handles[index], error: String(result.reason) });
```

An MCP client that exposes structured content directly can read `structuredContent`; use the host's actual return shape rather than
parsing human error messages as JSON. Inspect errors before retrying. Never relaunch accepted work or resend uncertain delivery to
recover from a parsing error. For independent parent work, let the batch continue in the client's background execution facility.

## Recover an existing agent

A Claude chat ending, MCP disconnect or lost tool response does not mean accepted work stopped. Reconnect to the same gateway data
directory and Codex home, then recover the existing worker before deciding whether any new work is needed.

1. Call `agents_list` to find live workers, or use `filter:"all"` for saved and unavailable history. Follow `next_cursor` to search more pages.
2. Call `agents_attach({"thread_id":"..."})`. It returns `active_turn_id`, `active_root_turn_id`, recorded `launch_turn_id`,
   `task_handles`, durable messages, children, the inherited context report, `can_send`, `reason`, and `dashboard_url`.
3. If you saved the original MCP `taskId`, continue `tasks/get`. Otherwise pass a returned `{thread_id,turn_id}` or
   `{thread_id,message_id}` handle to `agents_wait` or `agents_result`. Attachment does not recreate an original MCP task ID.
   If a saved native thread has no recovered task handle, `agents_result` with its `thread_id` reads the latest result.
4. To provide new guidance when `can_send` is true, call `agents_send`. It steers active work by default; set `mode:"queue"` to defer.
   To deliver an already queued message now, use `agents_steer` with that message ID and the observed active turn ID.
5. Cancel one task with `agents_cancel` and its exact turn/message handle. Use `agents_stop` for the agent and its gateway descendants.

Attachment is observational (`attachment_mode:"observe"`): it does not launch or resume work, reload a saved thread, replace context,
adopt a native thread into gateway management, or reparent existing children. `gateway_managed` identifies gateway agent records.
Known native threads from the same Codex home can be inspected; unknown threads fail. An unavailable runtime, archived session or
separate-process owner can still prevent messaging. Inspect `can_send` and `reason` before sending. Sending explicitly to a saved
thread resumes it through the normal delivery path. Never relaunch or resend accepted work solely because its caller disconnected.

## Delegate children

Codex workers use native subagent launch, message, wait and close tools for their children. Those children follow Codex lifecycle
and permission rules. External callers can still provide `parent_id` to `agents_launch` for an explicit gateway child. Gateway
children inherit attachments, saved context and explicit parent effort, with no elevation of the parent's sandbox or workspace.
`max_children` and `max_depth` constrain gateway children; they do not configure native Codex subagent limits. Use `agents_children`
to inspect gateway relationships. The dashboard can also show native children without extending recursive gateway control to them.

## Cancel precisely and retry safely

`agents_stop` is a broad Stop: it interrupts the agent and, by default, its gateway descendants, and removes queued follow-ups.
Use it when the user wants that agent/group stopped.

For one MCP task, use `tasks/cancel` with its original `taskId`. It follows native continuation segments of that task's logical root
in the same session, while preserving independent later roots and other queued messages. Cancellation waits for observed termination;
an interrupt acknowledgement alone does not prove that work stopped. Recorded cancellation intents also stop late continuations.
Without a task handle, use `agents_cancel` with the original `thread_id` plus its `turn_id` or queued `message_id`.
For an ordinary tool call that is still in flight, the client's `notifications/cancelled` targets the original request ID.
The HTTP/CLI protocol names the same narrow operation `agents.cancel`.

Preserve a stable UUID `request_id` when retrying the same launch or message. An `uncertain` result needs inspection of the recorded
conversation, not a fresh launch. A transport disconnect does not mean the daemon stopped or rejected the work.
The gateway must stay running to service external parent operations. Codex approval waits require the original approval client. Grok approval relay is available on live workspace turns.
