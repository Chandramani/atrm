import pytest

from son_of_anton.skills import load_skills


def add(folder, name, body="Read notes first.", description="Prepare a brief"):
    (folder / name).mkdir(parents=True)
    (folder / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}")


def test_built_in_skills_load_without_a_user_folder(tmp_path):
    for skills in (load_skills(), load_skills(tmp_path / "absent")):
        assert set(skills) == {"daily-brief", "weekly-review", "research-folder"}
        assert all(s["builtin"] and s["instructions"].strip() for s in skills.values())


def test_user_skills_are_added_and_can_replace_a_built_in(tmp_path):
    add(tmp_path, "brief")
    add(tmp_path, "daily-brief", body="My own way.")
    skills = load_skills(tmp_path)
    assert skills["brief"]["instructions"] == "Read notes first." and not skills["brief"]["builtin"]
    assert skills["daily-brief"]["instructions"] == "My own way." and not skills["daily-brief"]["builtin"]
    assert skills["weekly-review"]["builtin"]


def test_malformed_skill_rejected(tmp_path):
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "SKILL.md").write_text("Missing metadata")
    with pytest.raises(ValueError):
        load_skills(tmp_path)
