# Changelog

## 0.1.0a3

- Let a Grok workspace agent start subagents by pre-allowing the Task rule, and answer tool approvals over the live channel instead of dismissing them as non-interactive.
- Relay a permission request as soon as Grok sends it, including a request that arrives before the tool input.
- Show Grok screenshots, viewed files, fetched links, and MCP tools in the session sources and transcript.
- Load the caller's enabled plugins into the Grok process and record the tools, MCP servers, and plugins that session actually uses.
- Send attached images to Grok as image content, alongside the local path.

## 0.1.0a2

- Install and update the bundled Claude skill alongside the caller-context hook, preserving replaced content.
- Migrate older hook registrations without duplicating exporters or removing unrelated hooks.
- Discover shared personal skills and project skills linked within their working tree.
- Preserve valid compacted Claude conversation ancestry while rejecting real parent cycles.
- Keep the public transcript available by reference and consult it on demand instead of loading it automatically.
- Report whether caller inheritance was enabled, and explain clean launches in the context inspector.
- Recover existing agents with an observational attach tool and documented task handles.
- Capture observed Git workspace changes made through shell commands, scripts, and commits, alongside native file events.
- Separate the task brief and context-usage cards in the inspector.
- Show the latest changed-files summary above the composer and native context usage on hover.
- Remember the browser's steer/queue preference, defaulting to steer for active agents.
- List session-scoped background shells reported by Codex and distinguish running tools from public thinking summaries.
- Keep expanded commands and their output in the main chat scroll, preserving the position while inspecting older activity.
- Include an optional Linux/WSL startup service for the native Codex backend and gateway.

## 0.1.0a1

Initial public alpha.

- Launch and control local Codex agents from Claude Code through MCP.
- Inspect conversations, readable reasoning summaries, attachments, and recorded file diffs.
- Queue or steer follow-ups, cancel an exact task, and stop agent groups.
- Inspect inherited context with explicit source and trust boundaries.
- Release idle delegated threads and resume them on demand.
- Run with portable local process management and Unix socket or loopback WebSocket transport.
- Include fictional demo screenshots, contribution guidance, dependency notices, and automated checks.

macOS support is experimental and has not been exercised on a macOS machine.
