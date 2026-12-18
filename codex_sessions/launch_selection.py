"""Selections for caller context and worker integrations."""
from fnmatch import fnmatchcase

GROUPS = ("instructions", "memories", "skills", "plugins", "mcps")


def selection_schema():
    return {"type": "object", "description": "Choose what to carry over. Omitted categories keep their defaults.",
            "additionalProperties": False, "properties": {
                **{key: {"oneOf": [{"type": "boolean"},
                                  {"type": "array", "maxItems": 64, "items": {"type": "string", "maxLength": 256}}],
                         "description": "Use true, false, or an allowlist of names or path patterns."}
                   for key in GROUPS},
                "conversation": {"type": "boolean", "description": "Pass the caller transcript reference."},
            }}


def validate_selection(value):
    if not isinstance(value, dict) or value.keys() - {*GROUPS, "conversation"}:
        raise ValueError("inherit must select instructions, memories, skills, plugins, mcps, or conversation")
    for key, allowed in value.items():
        if type(allowed) is bool:
            continue
        if (key == "conversation" or not isinstance(allowed, list) or len(allowed) > 64
                or any(not isinstance(item, str) or not item.strip() or len(item) > 256 for item in allowed)):
            raise ValueError(f"inherit.{key} must be true, false, or a list of up to 64 nonempty patterns")
    return value


def child_selection(parent, requested):
    for key, value in requested.items():
        previous = parent.get(key, True)
        if previous is True or value is False or value == previous:
            continue
        if isinstance(previous, list) and isinstance(value, list) and set(value) <= set(previous):
            continue
        raise ValueError(f"A child cannot broaden inherit.{key} beyond the parent's selection")
    return {**parent, **requested}


def selected(allowed, *names):
    if type(allowed) is bool:
        return allowed
    candidates = [name.replace("\\", "/") for name in names if isinstance(name, str) and name]
    return any(fnmatchcase(candidate, pattern.replace("\\", "/"))
               for pattern in allowed for name in candidates for candidate in (name, name.rsplit("/", 1)[-1]))


def select_context(context, selection):
    if not selection:
        return context
    result = dict(context)
    include_conversation = selection.get("conversation", True)
    for key in ("instructions", "memories", "skills"):
        if key not in context:
            continue
        result[key] = [entry for entry in context[key]
                       if (include_conversation if entry.get("kind") == "caller-history-reference"
                           else selected(selection.get(key, True), entry.get("source"), entry.get("path"), entry.get("name")))
                       and (not entry.get("plugin") or selected(selection.get("plugins", True), entry["plugin"]))]
    if "plugin_dirs" in result and "plugins" in selection:
        result["plugin_dirs"] = [item for item in result["plugin_dirs"]
                                 if isinstance(item, dict) and selected(selection["plugins"], item.get("name"))]
    if "plugins" in selection and "enabledPlugins" in context.get("settings", {}):
        settings = result["settings"] = dict(context["settings"])
        settings["enabledPlugins"] = {key: value for key, value in settings["enabledPlugins"].items()
                                      if selected(selection["plugins"], key)}
    if not include_conversation:
        result.pop("conversation", None)
        if "caller" in result:
            result["caller"] = {key: value for key, value in result["caller"].items() if key != "transcript_path"}
    return result
