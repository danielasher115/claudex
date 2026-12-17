import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "linux", reason="The Grok browser launcher configures the Linux cache")
def test_grok_browser_uses_a_disposable_cache_and_keeps_installed_binaries(tmp_path):
    browser_bin = tmp_path / "node"
    browser_bin.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib\n"
        "cache = pathlib.Path(os.environ['XDG_CACHE_HOME'])\n"
        "(cache / 'browser-runtime').touch()\n"
        "print(json.dumps([str(cache), os.environ['PLAYWRIGHT_BROWSERS_PATH']]))\n"
    )
    browser_bin.chmod(0o755)
    previous_cache = tmp_path / "shared-cache"
    browser_store = previous_cache / "ms-playwright"
    browser_store.mkdir(parents=True)
    launcher = Path(__file__).resolve().parents[1] / "scripts" / "grok-browser.py"
    env = {**os.environ, "XDG_CACHE_HOME": str(previous_cache), "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    env.pop("PLAYWRIGHT_BROWSERS_PATH", None)

    result = subprocess.run([sys.executable, str(launcher)], check=True, capture_output=True, text=True, env=env, timeout=10)

    cache, binaries = map(Path, json.loads(result.stdout))
    assert cache != previous_cache and not cache.exists()
    assert binaries == browser_store and binaries.is_dir()
