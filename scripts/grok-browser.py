"""Run Grok's browser MCP with disposable cache and installed browser binaries."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    cli = Path(__file__).resolve().parent / "node_modules" / "@playwright" / "mcp" / "cli.js"
    env = os.environ.copy()
    cache = Path(env.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(cache / "ms-playwright"))
    signal.signal(signal.SIGTERM, terminate)
    with tempfile.TemporaryDirectory(prefix="claudex-browser-") as cache_dir:
        env["XDG_CACHE_HOME"] = cache_dir
        with subprocess.Popen(
            ["node", str(cli), "--browser", "firefox", "--headless", "--isolated"], env=env
        ) as browser_mcp:
            try:
                return browser_mcp.wait()
            finally:
                if browser_mcp.poll() is None:
                    browser_mcp.terminate()
                    try:
                        browser_mcp.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        browser_mcp.kill()


if __name__ == "__main__":
    sys.exit(main())
