import asyncio
import re
import time


class Models:
    def __init__(self, service):
        self.service = service
        self.cached = None
        self.at = 0
        self.lock = asyncio.Lock()

    async def get(self, refresh=False):
        async with self.lock:
            if not refresh and self.cached and time.monotonic() - self.at < 300:
                return self.cached
            rows, cursor = [], None
            while True:
                result = await self.service.rpc.call("model/list", {"includeHidden": False, "cursor": cursor})
                rows.extend(result.get("data", []))
                cursor = result.get("nextCursor")
                if not cursor:
                    break
            if not rows:
                raise ValueError("The Codex runtime returned no available models")
            def model_id(row):
                return row.get("model") or row["id"]

            families = {}
            for row in rows:
                match = re.fullmatch(r"gpt-(\d+(?:\.\d+)*)-([a-z]+)", model_id(row))
                if not match:
                    continue
                version = tuple(map(int, match[1].split(".")))
                family = match[2]
                if family not in families or version > families[family][0]:
                    families[family] = (version, row)
            workhorse = max((candidate for family, candidate in families.items() if family in ("sol", "codex")),
                            key=lambda candidate: candidate[0], default=None)
            default = workhorse[1] if workhorse else next((row for row in rows if row.get("isDefault")), rows[0])
            models = []
            for row in rows:
                model = model_id(row)
                efforts = [e["reasoningEffort"] for e in row.get("supportedReasoningEfforts", [])]
                tier = "frontier" if "astra" in model else "fast" if "luna" in model else "balanced"
                comparison = {"frontier": "Fable / Opus-style demanding work at max", "fast": "Haiku-style fast delegated work", "balanced": "Sonnet-style everyday coding"}[tier]
                if model.endswith("-sol"):
                    comparison = "Opus / Sonnet-style coding at max"
                models.append({"id": model, "name": row.get("displayName", model), "description": row.get("description", ""), "is_default": model == model_id(default),
                               "efforts": efforts, "default_effort": "high" if "high" in efforts else row.get("defaultReasoningEffort", "medium"), "runtime_default_effort": row.get("defaultReasoningEffort"),
                               "modalities": row.get("inputModalities", ["text"]), "tier": tier, "claude_comparison": comparison, "legacy": "Older" in row.get("description", "") or "Previous" in row.get("description", "")})
            balanced = model_id(default)
            aliases = {"sonnet": balanced}
            model_aliases = {family: model_id(row) for family, (_, row) in sorted(families.items())}
            if "astra" in model_aliases:
                aliases.update(opus=model_aliases["astra"], fable=model_aliases["astra"])
            if "luna" in model_aliases:
                aliases["haiku"] = model_aliases["luna"]
            self.cached = {"default_model": balanced, "default_effort": next(m["default_effort"] for m in models if m["id"] == balanced),
                           "models": models, "model_aliases": model_aliases, "claude_aliases": aliases,
                           "comparison_note": "Claude comparisons describe similar task roles, not measured capability equivalence. These launches always use Codex/OpenAI models.",
                           "sources": ["https://developers.openai.com/api/docs/models", "https://developers.openai.com/api/docs/guides/model-selection", "https://platform.claude.com/docs/en/models/overview"]}
            self.at = time.monotonic()
            return self.cached

    async def resolve(self, requested=None):
        catalog = await self.get()
        if not requested:
            return catalog["default_model"]
        if not isinstance(requested, str):
            raise ValueError("model must be a Codex family name, exact model ID or Claude task-tier alias")
        requested = requested.strip()
        alias = requested.lower().split("[", 1)[0]
        match = re.search(r"(?:^|[.:])claude-(sonnet|opus|haiku|fable)(?:-|$)", alias)
        if match:
            alias = match.group(1)
        resolved = catalog["model_aliases"].get(alias) or catalog["claude_aliases"].get(alias, requested)
        if resolved not in {m["id"] for m in catalog["models"]}:
            raise ValueError(f"Model {requested} is not available in this Codex catalog. Call models.list for available IDs.")
        return resolved
