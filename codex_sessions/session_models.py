"""Persist settings for subsequent turns sent through Claudex."""
import json

from .grok import GROK_PERMISSION_MODES


CACHE_WARNING = (
    "Changing model or effort may reprocess the conversation and write a fresh prompt cache, "
    "which can increase token usage. Higher reasoning effort can also use more reasoning tokens."
)


class SessionModels:
    def __init__(self, service):
        self.service = service
        self.db = service.db
        self.db.execute("CREATE TABLE IF NOT EXISTS session_models (session_id TEXT PRIMARY KEY, model TEXT NOT NULL, effort TEXT)")
        self.db.commit()

    def get(self, session_id):
        row = self.db.execute("SELECT model, effort FROM session_models WHERE session_id=?", (session_id,)).fetchone()
        return dict(row) if row else None

    def turn_parameters(self, session_id):
        settings = self.get(session_id) or {}
        return {key: value for key, value in settings.items() if value is not None}

    async def set(self, session_id, params):
        requested_model, requested_effort = params.get("model"), params.get("effort")
        permission_mode = params.get("permission_mode")
        relay = params.get("relay_permissions")
        if "relay_permissions" in params and type(relay) is not bool:
            raise ValueError("relay_permissions must be a boolean")
        model_change = any(value is not None for value in (requested_model, requested_effort))
        if not model_change and permission_mode is None and relay is None:
            raise ValueError("Choose a model, reasoning effort, or Grok approval setting")
        for value in (requested_model, requested_effort):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError("Model and reasoning effort must be nonempty strings")
        if permission_mode is not None and permission_mode not in GROK_PERMISSION_MODES:
            raise ValueError("Grok permission_mode must be dontAsk or auto")

        async with self.service.turn_locks[session_id]:
            session = await self.service.session(session_id, fresh=True)
            if not session["can_send"]:
                raise ValueError(session.get("reason") or "This session is unavailable for settings changes")
            request = None
            if permission_mode is not None or relay is not None:
                if session.get("provider") != "grok":
                    raise ValueError("Permission mode and relay can only be changed for Grok sessions")
                if relay and session.get("sandbox") == "read-only":
                    raise ValueError("Grok approval relay requires a live workspace turn")
                agent = self.service.protocol.agent(session_id)
                if not agent:
                    raise ValueError("This Grok session is not managed by Claudex")
                request = json.loads(agent["request_json"])
                if permission_mode is not None:
                    request["next_permission_mode"] = permission_mode
                if relay is not None:
                    request["relay_permissions"] = relay
            result = {"thread_id": session_id, "applies_to": "next_turn"}
            if model_change:
                model, effort = await self.resolve(session_id, session, requested_model, requested_effort)
                result.update(model=model, effort=effort, warning=CACHE_WARNING)
            with self.db:
                if model_change:
                    self.db.execute(
                        "INSERT INTO session_models VALUES (?,?,?) ON CONFLICT(session_id) DO UPDATE SET model=excluded.model, effort=excluded.effort",
                        (session_id, model, effort),
                    )
                if request is not None:
                    self.db.execute("UPDATE agents SET request_json=? WHERE session_id=?", (json.dumps(request), session_id))
                    if permission_mode is not None:
                        result["permission_mode"] = permission_mode
                    if relay is not None:
                        result["relay_permissions"] = relay
            self.service.changed(session_id)
            return result

    async def resolve(self, session_id, session, requested_model, requested_effort):
        previous = self.get(session_id) or session
        preferred = requested_model or previous.get("model")
        if not preferred:
            raise ValueError("The current model is unknown. Choose a model along with the reasoning effort.")
        if session.get("provider") == "grok":
            model = preferred.strip()
            effort = requested_effort or (previous.get("effort") if model == previous.get("model") else None)
            self.service.grok.validate(model, effort, session["sandbox"])
        else:
            model = await self.service.models.resolve(preferred)
            catalog = await self.service.models.get()
            info = next((row for row in catalog["models"] if row["id"] == model), None)
            if info is None:
                raise ValueError("The available models changed. Reload the catalog and retry.")
            efforts = info["efforts"]
            if requested_effort is not None and requested_effort not in efforts:
                raise ValueError(f"Effort {requested_effort} is not supported by {model}")
            previous_effort = previous.get("effort")
            default_effort = info["default_effort"] if info["default_effort"] in efforts else next(iter(efforts), None)
            effort = requested_effort or (previous_effort if previous_effort in efforts else default_effort)
        return model, effort
