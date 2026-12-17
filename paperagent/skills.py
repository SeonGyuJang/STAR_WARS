"""Reading skills: the rules the paper and tech bots follow, kept as Agent Skills
(paperagent/skills/<name>/SKILL.md plus references/<stage>.md).

Each Claude call gets its skill's SKILL.md (the ground rules and the final
self-check) and the guide for its own stage, after the stage's instructions.
Editing these files changes how every stage reads and answers - no code change.
The folders follow the Agent Skills format, so they can also be uploaded with
the Skills API or used in Claude Code as they are.
"""
import re
from functools import lru_cache
from pathlib import Path

from . import config

SKILLS_DIR = Path(__file__).resolve().parent / "skills"

# (skill, stage guide) for each call the agent makes
STAGES = {
    "screen": ("paper-review", "screening"),
    "read": ("paper-review", "reading"),
    "judge": ("paper-review", "judging"),
    "write": ("paper-review", "writing"),
    "card": ("paper-review", "cards"),
    "tech_screen": ("tech-explainer", "screening"),
    "tech_write": ("tech-explainer", "writing"),
}

_FRONT = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


@lru_cache(maxsize=None)
def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def meta(name: str) -> dict:
    """The SKILL.md frontmatter (name, description)."""
    m = _FRONT.match(_read(SKILLS_DIR / name / "SKILL.md"))
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def text(name: str, stage: str | None = None) -> str:
    """SKILL.md body (without frontmatter) and the stage guide, or '' if the skill is missing."""
    body = _FRONT.sub("", _read(SKILLS_DIR / name / "SKILL.md"), count=1).strip()
    if not body:
        return ""
    guide = _read(SKILLS_DIR / name / "references" / f"{stage}.md").strip() if stage else ""
    return body + (f"\n\n{guide}" if guide else "")


def apply(stage_key: str, system: str) -> str:
    """The stage's system prompt with its skill appended (unchanged when skills are off or missing)."""
    if not config.SKILLS_ENABLED or stage_key not in STAGES:
        return system
    name, stage = STAGES[stage_key]
    skill = text(name, stage)
    if not skill:
        return system
    return (f"{system}\n\nFollow this skill while you work. It overrides nothing above; it says how to be accurate.\n"
            f"<skill name=\"{name}\" stage=\"{stage}\">\n{skill}\n</skill>")


def active() -> list[dict]:
    """The skills in use, for the settings page."""
    if not config.SKILLS_ENABLED:
        return []
    names = sorted({n for n, _ in STAGES.values()})
    return [{"name": n, "description": meta(n).get("description", ""),
             "stages": [s for k, (sn, s) in STAGES.items() if sn == n]} for n in names if text(n)]
