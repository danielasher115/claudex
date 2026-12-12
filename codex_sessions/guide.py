from pathlib import Path

SKILL_NAME = "claudex"
SKILL_URI = f"claudex://skills/{SKILL_NAME}"
SKILL_PATH = Path(__file__).parent / "skills" / SKILL_NAME / "SKILL.md"


def read_skill():
    return SKILL_PATH.read_text(encoding="utf-8")
