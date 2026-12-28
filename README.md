<img src="ui/public/assets/favicon.svg" width="56" height="56" alt="Claudex logo" />

# Claudex

**Codex agents for Claude Code.**

[![CI](https://github.com/danielasher115/claudex/actions/workflows/ci.yml/badge.svg)](https://github.com/danielasher115/claudex/actions/workflows/ci.yml)
[MIT license](LICENSE)

Give Claude Code a crew of Codex agents, then follow their work in a local dashboard. Read conversations, inspect changes,
steer a running agent, and keep the caller's instructions and context visible in one place.

Claudex is an independent community project. It is not an official OpenAI or Anthropic product.

![Claude delegates a review to Codex, then queues and steers a follow-up in the live dashboard](docs/videos/feature-review.gif)

Claude implements CSV export while Codex reviews edge cases. This 28-second excerpt pauses on the Codex launch and task receipt
before switching to the live dashboard.
[Longer feature walkthrough](https://github.com/danielasher115/claudex/releases/download/v0.1.0-alpha.1/feature-review-live.webm)
(hosted as a release download, outside Git history). [Capture details](docs/videos/README.md).

## What you get

- **One workspace for your agents.** Live activity, searchable conversations, project groups, pinned sessions, and saved history.
- **Control while work is happening.** Queue a follow-up, steer the current turn, stop an agent, or resume saved work.
- **A reviewable handoff.** Read messages and tool output, inspect per-run unified or split diffs, and preview supported attachments.
- **Context you can inspect.** See inherited instructions, memories, skills, model settings, and the runtime's available integrations.
- **Plan usage at a glance.** See native account allowances, scheduled reset times, and earned reset credits. Redeem a reset with confirmation.
- **Compact agent monitoring.** Newest-first discovery, bounded status summaries, explicit full details, and Code Mode batching guidance.
- **One gateway for every caller.** The dashboard, CLI, and MCP clients share the same local state and delivery rules.

## Quick start

You need Python 3.11+, an installed and authenticated Codex CLI with app-server support, and Claude Code if you want Claude to delegate.
Codex access and model usage are provided by your own Codex installation and account.

Install from GitHub with [pipx](https://pipx.pypa.io/stable/installation/):

```bash
pipx install git+https://github.com/danielasher115/claudex.git
```

There is no PyPI release to install. The repository includes the built dashboard. Node.js is optional for UI development and Node-based MCP servers.

### Optional Grok runtime

Install [Grok CLI](https://docs.grok.com/build/overview) and run `grok login` in the same environment as the Claudex gateway.
Choose **Grok CLI** in the launch form or pass `provider: "grok"` to `agents_launch`. The runtime uses its own configured model,
permissions, and integrations. Set `CLAUDEX_GROK_BIN` to point the gateway at an alternate Grok executable.

Claudex streams text, reasoning summaries and tool activity from Grok, and queues follow-ups against the same native session ID.
Inherited Claude rules, memory and skill references travel with the handoff. Grok discovers compatible tools and MCP servers through
its local configuration. Constrained Grok workspaces use the CLI's filesystem sandbox on Linux, WSL2 and macOS.

For browser work, configure a browser MCP in the Grok installation that Claudex uses. On WSL2 and Linux, the Firefox launcher
below gives each browser process a temporary cache and reuses the installed browser binaries. Set it up from this checkout.

```bash
browser_dir="$HOME/.local/share/claudex/browser"
npm install --prefix "$browser_dir" --save-exact @playwright/mcp@0.0.84
PLAYWRIGHT_SKIP_BROWSER_GC=1 node "$browser_dir/node_modules/playwright/cli.js" install firefox
install -m 0644 scripts/grok-browser.py "$browser_dir/launch.py"
grok mcp add --scope user playwright -- "$(command -v python3)" "$browser_dir/launch.py"
grok mcp doctor playwright
```

For launches that need the browser, use `sandbox: "workspace-write"` and `permission_mode: "auto"`. The browser tool remains
subject to Grok's permission policy. New turns load the Grok configuration, including follow-ups to saved sessions.
An isolated browser starts with a fresh profile.


### Windows PowerShell

Start Codex in one terminal and leave it running:

```powershell
codex app-server --listen ws://127.0.0.1:4500
```

In a second terminal:

```powershell
claudex start --codex-url ws://127.0.0.1:4500
claudex status
```

### Linux and WSL

If your Codex installation already provides its local control socket, use it directly:

```bash
claudex start
claudex status
```

For a standalone app-server, start your own Unix socket in another terminal:

```bash
codex app-server --listen unix:///tmp/claudex-codex.sock
```

Then connect to it:

```bash
claudex start --socket /tmp/claudex-codex.sock
```

Open **[claudex.localhost:8765](http://claudex.localhost:8765)**. The public local address stays stable while the backend selects a free port.
`claudex status` prints the current address and connection details. Stop the gateway with `claudex stop`.

Linux/WSL and native Windows are validated by the test suite, with Python 3.11 and 3.13 checked in CI. macOS is untested.
See [setup and troubleshooting](docs/setup.md) for platform details, custom ports, and data locations.

### Connect Claude Code

Keep Claudex running and add this stdio MCP server to your Claude Code configuration:

```json
{
  "mcpServers": {
    "claudex": {
      "command": "claudex",
      "args": ["mcp"]
    }
  }
}
```

The server name `claudex` matches the optional caller-context hook. Use the same user and data directory as the dashboard.
The app's **Connect Claude** dialog also shows the configuration for your running instance.

Install the bundled Claudex skill and the hook that exports the launching Claude conversation:

```bash
claudex install-claude-context
```

This installs the skill in Claude's personal skills directory and updates its user settings, preserving backups of replaced content.
Claude reloads hook settings live. Re-read the `claudex` skill and reconnect only the Claudex MCP server to refresh its tools.
Without the hook, agents can still launch; you can pass a `session_summary` for the handoff.
For Claude on Windows talking to Claudex inside WSL, see the [WSL MCP configuration](docs/setup.md#windows-claude-with-a-wsl-gateway).

## See the work

The floating resource card opens Subagents, Sources and Changes beside the parent chat. Sources include child-agent screenshots,
files and links without opening each chat. Tabs support middle-click closing, drag reordering and a context menu. Use Alt+W to close,
Alt+Shift+T to reopen, and Alt+PageUp/PageDown to switch; the keyboard help lists the remaining shortcuts.

Follow active agents and browse projects:

![Claudex overview with active agents and project navigation](docs/images/overview-light.png)

Review the agent's recorded changes in a split diff:

![Dark split diff review with changed files and line numbers](docs/images/changes-dark.png)

These two screenshots render the real frontend with fictional local data.
[Regenerate them](docs/development.md#demo-screenshots) without starting Codex or making model requests.

### Keep a shell running

Turn on **Keep alive** above the chat composer before the worker finishes. Claudex retains the original Codex thread or
live Grok ACP process and its MCP servers between turns. The switch is saved per session and defaults to off. Changing launch
settings can require a new process. A stopped runtime cannot recover processes that already exited. Turning the switch off
restores idle cleanup.

For interactive work on WSL, Linux or macOS, install `tmux` in the gateway environment. Choose **New terminal** to start a
local shell in the session workspace. **Detach** leaves it running. Use **Attach** to return or **End terminal** to stop it.
These terminals run as your local user, independently of Codex and Grok. Use the terminal icon on a recorded command or a
shell code block to review and run a fresh copy. Codex's native background terminal inventory supports viewing only.

## Use it from the CLI

```bash
claudex models
claudex call agents.list --json -
```

For the second command, supply a JSON object on stdin, such as `{}`. For a launch, save the request below as `request.json`,
replace the workspace path with your project, and run `claudex call agents.launch --json request.json`:

```json
{
  "prompt": "Review the project and report the most useful small improvement.",
  "cwd": "/absolute/path/to/project",
  "name": "Project review",
  "sandbox": "workspace-write"
}
```

The launch returns a thread ID immediately. Use `agents.status`, `agents.wait`, and `agents.result` to follow it.
See the [agent protocol](docs/agent-protocol.md) for attachments, exact message targeting, retries, and child agents.

## Local by design

Claudex listens on loopback and uses your local Codex app-server. It stores gateway state, prepared attachments, and a local
protocol token in your user state directory. Set `CLAUDEX_DATA_DIR` or pass `--data-dir` to select another instance.
Claudex does not include Codex credentials or host a model service.

Treat the dashboard and MCP connection as access to your local coding agents. Keep them private. Context inheritance can include
project instructions, memories, and public caller history. Native Codex sandbox and approval policy remain authoritative.
Read [security](SECURITY.md) before changing how the gateway is exposed.

## Development and documentation

```bash
git clone https://github.com/danielasher115/claudex.git
cd claudex
python -m venv .venv
# Activate .venv for your shell, then:
python -m pip install -e '.[dev]'
```

UI dependencies are installed separately: run `npm ci` in `ui/`, then `npm run build` to rebuild the packaged dashboard.
See [development](docs/development.md) for checks and demo screenshots.

- [Setup, platform notes, and troubleshooting](docs/setup.md)
- [Agent protocol and context inheritance](docs/agent-protocol.md)
- [Architecture and change paths](docs/architecture.md)
- [Delegated thread lifecycle](docs/thread-lifecycle.md)
- [Contributing](CONTRIBUTING.md) and [security policy](SECURITY.md)

Licensed under the [MIT License](LICENSE).
