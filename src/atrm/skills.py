import hashlib
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

import yaml

BUILTIN = Path(__file__).parent / "builtin_skills"


def load_skills(directory=None):
    """The skills that ship with ATRM, plus the user's own. A user skill replaces a built-in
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


class SkillError(ValueError):
    """Something about a skill that the person writing it can fix."""


def clean_skill(given):
    """A skill as it will be saved, from what the interface sent: (name, the text of SKILL.md)."""
    name = str(given.get("name", "")).strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name):
        raise SkillError("A skill's name uses lower-case letters, digits and hyphens, up to 40 characters, "
                         "for example meeting-prep.")
    description = " ".join(str(given.get("description", "")).split())
    if not description or len(description) > 300:
        raise SkillError("Say in one line, up to 300 characters, what the skill is for.")
    instructions = str(given.get("instructions", "")).strip()
    if not instructions or len(instructions) > 40000:
        raise SkillError("Write the steps to follow, up to 40,000 characters.")
    if re.search(r"^---\s*$", instructions, re.M):
        raise SkillError("The steps cannot contain a line that is only ---.")
    tools = given.get("tools") or []
    if not isinstance(tools, list) or not all(isinstance(t, str) and re.fullmatch(r"[A-Za-z0-9_*-]{1,80}", t.strip()) for t in tools):
        raise SkillError("Tools are names such as read_file, with * as a wildcard, for example gmail_*.")
    header = {"name": name, "description": description}
    if tools:
        header["tools"] = [t.strip() for t in tools]
    front = yaml.safe_dump(header, sort_keys=False, allow_unicode=True, width=1000, default_flow_style=None).strip()
    return name, f"---\n{front}\n---\n{instructions}\n"


_UNSET = object()


@contextmanager
def skill_lock(directory):
    """Serialize cooperating local editors; not fencing against arbitrary filesystem edits."""
    import fcntl

    root = Path(directory)
    if root.is_symlink():
        raise SkillError('Skill directory cannot be a symbolic link')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = root / '.skills.lock'
    descriptor = os.open(lock_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'a') as stream:
        os.chmod(stream.name, 0o600)
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def skill_revision(directory, name):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,39}', name):
        raise SkillError('Invalid skill name')
    root = Path(directory)
    target = root / name / 'SKILL.md'
    if root.is_symlink() or target.parent.is_symlink() or target.is_symlink():
        raise SkillError('Skill paths cannot be symbolic links')
    path = target if target.is_file() else BUILTIN / name / 'SKILL.md'
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def save_skill(directory, name, text, *, expected_revision=_UNSET):
    """Same editor backend, now atomic and optionally bound to an inspected base."""
    with skill_lock(directory):
        current = skill_revision(directory, name)
        if expected_revision is not _UNSET and current != expected_revision:
            raise SkillError('Skill changed after drafting; inspect and prepare a new draft')
        folder = Path(directory) / name
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, temporary = tempfile.mkstemp(prefix='.skill-', dir=folder)
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, folder / 'SKILL.md')
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def remove_skill(directory, name):
    """Remove a user override; built-in skills remain available."""
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,39}', name):
        return False
    with skill_lock(directory):
        skill_revision(directory, name)
        folder = Path(directory) / name
        path = folder / 'SKILL.md'
        if not path.is_file():
            return False
        path.unlink()
        if not any(folder.iterdir()):
            folder.rmdir()
        return True
