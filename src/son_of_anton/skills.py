import re
from pathlib import Path

import yaml

BUILTIN = Path(__file__).parent / "builtin_skills"


def load_skills(directory=None):
    """The skills that ship with Son of Anton, plus the user's own. A user skill replaces a built-in
    one of the same name."""
    skills = {}
    for source in (BUILTIN, directory):
        if source is None or not Path(source).is_dir():
            continue
        found = set()
        for path in sorted(Path(source).glob("*/SKILL.md")):
            text = path.read_text()
            if len(text) > 50000:
                raise ValueError(f"Skill too large: {path}")
            match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.DOTALL)
            if not match:
                raise ValueError(f"Missing YAML frontmatter: {path}")
            metadata = yaml.safe_load(match[1])
            name = metadata["name"]
            if not re.fullmatch(r"[a-z0-9-]+", name) or name in found:
                raise ValueError(f"Invalid or duplicate skill name: {name}")
            found.add(name)
            skills[name] = {
                "description": str(metadata["description"]),
                "instructions": match[2],
                "directory": str(path.parent.resolve()),
                "builtin": source is BUILTIN,
                # The only tools usable while this skill runs, as name patterns; None means all.
                "tools": [str(t) for t in metadata["tools"]] if metadata.get("tools") else None,
            }
    return skills
