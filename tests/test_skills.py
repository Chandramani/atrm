import pytest

from atrm.skills import load_skills


def add(folder, name, body="Read notes first.", description="Prepare a brief"):
    (folder / name).mkdir(parents=True)
    (folder / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}")


def test_built_in_skills_load_without_a_user_folder(tmp_path):
    for skills in (load_skills(), load_skills(tmp_path / "absent")):
        assert set(skills) == {"connection-guide", "daily-brief", "google-actions", "weekly-review", "research-folder", "job-search", "memory-review", "recovery-review", "runtime-review", "skill-authoring"}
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


async def test_skills_are_listed_added_changed_and_removed_from_the_web_interface(tmp_path, monkeypatch):
    from conftest import fake_client, response, text
    from test_cli import Client
    from test_server import TOKEN, http, run

    from atrm import cli
    from atrm.server import create_app

    path = tmp_path / "atrm.toml"
    path.write_text('model = "m"\n')
    model = fake_client(repeat=response([text("ok")]))
    monkeypatch.setattr(cli.anthropic, "AsyncAnthropic", Client(model))
    config, base = cli.load_config(path)
    async with http(create_app(config, base, token=TOKEN, config_path=path)) as client:
        listed = (await client.get("/api/skills")).json()["skills"]
        assert [s["name"] for s in listed] == ["connection-guide", "daily-brief", "google-actions", "job-search", "memory-review", "recovery-review", "research-folder", "runtime-review", "skill-authoring", "weekly-review"] and all(s["builtin"] for s in listed)
        assert "write_file" in next(skill for skill in listed if skill["name"] == "daily-brief")["tools"] and listed[0]["instructions"].startswith("1. ")

        prep = {"name": "meeting-prep", "description": "Prepare  for a meeting\nfrom past notes.",
                "instructions": "1. Search for the company.\n2. Propose three questions.", "tools": ["read_file", "search_files", "gmail_*"]}
        for bad in ({**prep, "name": "Meeting Prep"}, {**prep, "name": "../x"}, {**prep, "description": ""}, {**prep, "instructions": " "},
                    {**prep, "instructions": "a\n---\nname: other"}, {**prep, "tools": ["rm -rf"]}, {**prep, "tools": "read_file"}):
            assert (await client.post("/api/skills", json=bad)).status_code == 400
        assert not (tmp_path / "skills").exists()
        saved = {s["name"]: s for s in (await client.post("/api/skills", json=prep)).json()["skills"]}["meeting-prep"]
        assert saved == {"name": "meeting-prep", "description": "Prepare for a meeting from past notes.", "builtin": False, "replaces_builtin": False,
                         "instructions": "1. Search for the company.\n2. Propose three questions.", "tools": ["read_file", "search_files", "gmail_*"]}
        assert load_skills(tmp_path / "skills")["meeting-prep"]["tools"] == ["read_file", "search_files", "gmail_*"]   # the command line reads the same file

        # A conversation can follow it at once, and only the tools it names are offered.
        await run(client, "t", "Prep for Northwind", skill="meeting-prep")
        sent = model.messages.create.await_args.kwargs
        assert "Propose three questions." in sent["system"] and {t["name"] for t in sent["tools"]} == {"read_file", "search_files"}

        # Changing a built-in skill makes a copy of your own that replaces it; deleting the copy brings the original back.
        mine = {"name": "daily-brief", "description": "My brief.", "instructions": "Only list meetings."}
        changed = {s["name"]: s for s in (await client.post("/api/skills", json=mine)).json()["skills"]}["daily-brief"]
        assert changed["replaces_builtin"] and changed["instructions"] == "Only list meetings." and changed["tools"] == []
        restored = {s["name"]: s for s in (await client.delete("/api/skills/daily-brief")).json()["skills"]}["daily-brief"]
        assert restored["builtin"] and restored["instructions"].startswith("1. ")
        assert (await client.delete("/api/skills/daily-brief")).status_code == 400                # a built-in skill stays
        assert (await client.delete("/api/skills/meeting-prep")).status_code == 200 and not (tmp_path / "skills/meeting-prep").exists()
        assert (await client.post("/api/skills", json=prep, headers={"x-atrm-token": "wrong"})).status_code == 403
