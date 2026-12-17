"""Model and effort overrides for subsequent turns sent through Claudex."""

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
        if all(value is None for value in (requested_model, requested_effort)):
            raise ValueError("Choose a model or reasoning effort")
        for value in (requested_model, requested_effort):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError("Model and reasoning effort must be nonempty strings")

        async with self.service.turn_locks[session_id]:
            session = await self.service.session(session_id, fresh=True)
            if not session["can_send"]:
                raise ValueError(session.get("reason") or "This session is unavailable for model changes")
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
            self.db.execute(
                "INSERT INTO session_models VALUES (?,?,?) ON CONFLICT(session_id) DO UPDATE SET model=excluded.model, effort=excluded.effort",
                (session_id, model, effort),
            )
            self.db.commit()
            self.service.changed(session_id)
            return {"thread_id": session_id, "model": model, "effort": effort, "applies_to": "next_turn", "warning": CACHE_WARNING}
