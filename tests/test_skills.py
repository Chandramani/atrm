import pytest

from son_of_anton.skills import load_skills


def test_load_skill(tmp_path):
    folder = tmp_path / "brief"
    folder.mkdir()
    (folder / "SKILL.md").write_text(
        "---\nname: brief\ndescription: Prepare a brief\n---\nRead notes first."
    )
    assert load_skills(tmp_path)["brief"]["instructions"] == "Read notes first."


def test_malformed_skill_rejected(tmp_path):
    folder = tmp_path / "bad"
    folder.mkdir()
    (folder / "SKILL.md").write_text("Missing metadata")
    with pytest.raises(ValueError):
        load_skills(tmp_path)
