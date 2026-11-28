import re
from pathlib import Path

import yaml


def load_skills(directory):
    skills = {}
    for path in sorted(Path(directory).glob("*/SKILL.md")):
        text = path.read_text()
        if len(text) > 50000:
            raise ValueError(f"Skill too large: {path}")
        match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.DOTALL)
        if not match:
            raise ValueError(f"Missing YAML frontmatter: {path}")
        metadata = yaml.safe_load(match[1])
        name = metadata["name"]
        if not re.fullmatch(r"[a-z0-9-]+", name) or name in skills:
            raise ValueError(f"Invalid or duplicate skill name: {name}")
        skills[name] = {
            "description": str(metadata["description"]),
            "instructions": match[2],
            "directory": str(path.parent.resolve()),
        }
    return skills
