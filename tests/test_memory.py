import json

import pytest

from son_of_anton.memory import MemoryStore, memory_tools
from son_of_anton.tools import Registry


def test_remember_adds_updates_or_skips_and_keeps_history(tmp_path):
    store = MemoryStore(tmp_path / "m.jsonl")
    action, first = store.remember("fact", "Manager is  Sam", key="manager")
    assert (action, first["text"]) == ("add", "Manager is Sam")
    assert store.remember("fact", "manager is sam")[0] == "skip"
    action, second = store.remember("fact", "Manager is Priya", key="manager")
    assert action == "update"
    assert [m["text"] for m in store.active()] == ["Manager is Priya"]
    assert [m["text"] for m in store.history("manager")] == ["Manager is Sam", "Manager is Priya"]
    assert store.items[0]["superseded_by"] == second["id"]
    # A procedure with the same key is a different thing and does not replace the fact.
    assert store.remember("procedure", "Ask Priya before booking travel", key="manager")[0] == "add"
    reloaded = MemoryStore(tmp_path / "m.jsonl")
    assert len(reloaded.items) == 3 and len(reloaded.active()) == 2
    assert (tmp_path / "m.jsonl").stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError):
        store.remember("rumour", "x")
    with pytest.raises(ValueError):
        store.remember("fact", "   ")


def test_search_returns_nothing_when_nothing_matches(tmp_path):
    store = MemoryStore(tmp_path / "m.jsonl")
    store.remember("fact", "Renewal call with Northwind is on Thursdays")
    store.remember("episode", "2026-11-28 [daily] Asked: brief. Result: saved the brief")
    store.remember("procedure", "Briefs use British spelling", key="spelling")
    assert store.search("What is the weather in Paris?") == []
    assert store.search("the of and") == []
    assert [m["kind"] for m in store.search("Northwind renewal")] == ["fact"]
    assert {m["kind"] for m in store.search("brief")} == {"episode", "procedure"}      # "briefs" matches too
    assert store.search("briefs spelling")[0]["score"] == 1.0
    assert store.search("brief", kind="fact") == []
    assert [m["kind"] for m in store.search("renewing calls")] == ["fact"]


def test_forget_removes_the_memory_and_revives_nothing(tmp_path):
    store = MemoryStore(tmp_path / "m.jsonl")
    old = store.remember("fact", "Plan is Team", key="plan")[1]
    new = store.remember("fact", "Plan is Enterprise", key="plan")[1]
    assert store.forget(new["id"]) and not store.forget("nope")
    assert store.active() == [] and "Enterprise" not in (tmp_path / "m.jsonl").read_text()
    assert json.loads((tmp_path / "m.jsonl").read_text())["id"] == old["id"]


def test_standing_memory_lists_procedures_then_facts_and_no_episodes(tmp_path):
    store = MemoryStore(tmp_path / "m.jsonl")
    store.remember("fact", "Works at Acme")
    store.remember("episode", "2026-11-28 something happened")
    store.remember("procedure", "Save briefs in briefs/")
    assert store.standing() == ["- (procedure) Save briefs in briefs/", "- (fact) Works at Acme"]


async def test_remember_asks_first_and_recall_does_not(tmp_path):
    answers = iter([False, True])

    async def approve(name, arguments):
        return next(answers)

    registry = Registry(approve)
    store = MemoryStore(tmp_path / "m.jsonl")
    memory_tools(registry, store, "work")
    assert "denied" in (await registry.execute("remember", {"kind": "fact", "text": "Likes tea"}))["error"]
    assert store.items == []
    saved = await registry.execute("remember", {"kind": "fact", "text": "Likes tea", "key": "drink"})
    assert saved["action"] == "add" and store.items[0]["source"] == "work"
    assert await registry.execute("recall", {"query": "tea"}) == [{"kind": "fact", "text": "Likes tea", "id": saved["id"]}]
    assert await registry.execute("recall", {"query": "coffee"}) == []
    store.remember("episode", "2026-11-28 [a] Asked: find notice periods Result: 45 and 90 days")
    store.remember("episode", "2026-11-29 [b] Asked: weekly review Result: saved")
    assert [m["text"][:10] for m in await registry.execute("recall", {"recent": 5})] == ["2026-11-29", "2026-11-28"]
    assert len(await registry.execute("recall", {"query": "reviewed weeks"})) == 1      # stems match
    assert "error" in await registry.execute("remember", {"kind": "episode", "text": "x"})
