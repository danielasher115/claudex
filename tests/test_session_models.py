import asyncio
import sqlite3

import pytest

from test_smoke import message, service


def test_model_change_keeps_active_turn_and_applies_to_queued_followup(tmp_path):
    async def check():
        gateway = service(tmp_path)
        gateway.rpc.sessions["a"] = "active"
        original = gateway.rpc.call
        writes = []

        async def record(method, params=None):
            if method in ("thread/resume", "turn/start", "turn/interrupt", "turn/steer"):
                writes.append((method, params))
            return await original(method, params)

        gateway.rpc.call = record
        queued = await gateway.send("a", message("Continue when ready"))
        saved = await gateway.protocol.dispatch("agents.set_model", {"thread_id": "a", "model": "astra", "effort": "low"})
        assert saved["model"] == "gpt-6-astra" and saved["effort"] == "low"
        assert saved["applies_to"] == "next_turn"
        assert "fresh prompt cache" in saved["warning"]
        assert writes == []
        status = await gateway.protocol.dispatch("agents.status", {"thread_id": "a"})
        assert status["next_turn_settings"] == {"model": "gpt-6-astra", "effort": "low"}
        with sqlite3.connect(gateway.protocol.data_dir / "dashboard.sqlite") as db:
            assert db.execute("SELECT model, effort FROM session_models WHERE session_id='a'").fetchone() == ("gpt-6-astra", "low")

        await gateway.send("a", message("Steer the active turn", mode="steer", expected_turn_id="turn-active"))
        method, params = writes[-1]
        assert method == "turn/steer" and "model" not in params and "effort" not in params

        gateway.rpc.sessions["a"] = "idle"
        await gateway.start_queued(queued)
        assert [method for method, _ in writes] == ["turn/steer", "thread/resume", "turn/start"]
        assert writes[-1][1]["threadId"] == "a"
        assert writes[-1][1]["model"] == "gpt-6-astra"
        assert writes[-1][1]["effort"] == "low"
        assert writes[-1][1]["input"] == [{"type": "text", "text": "Continue when ready"}]

    asyncio.run(check())


def test_effort_only_keeps_model_and_invalid_effort_preserves_existing_choice(tmp_path):
    async def check():
        gateway = service(tmp_path)
        await gateway.session_models.set("a", {"model": "sol", "effort": "low"})
        updated = await gateway.session_models.set("a", {"effort": "medium"})
        assert (updated["model"], updated["effort"]) == ("gpt-6.1-sol", "medium")
        with pytest.raises(ValueError, match="not supported"):
            await gateway.session_models.set("a", {"model": "astra", "effort": "unknown"})
        assert gateway.session_models.get("a") == {"model": "gpt-6.1-sol", "effort": "medium"}

    asyncio.run(check())
