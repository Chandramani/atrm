from son_of_anton.context import (
    ContextBuilder,
    ResultGate,
    Scratchpad,
    estimate,
    scratch_tools,
    select_tools,
)
from son_of_anton.tools import Registry, Tool


def test_builder_fills_by_priority_keeps_layout_and_reports():
    def build(budget):
        return (ContextBuilder(budget)
                .add("Instructions", "Be helpful. " * 10, 0, required=True)
                .add("Memory", "\n".join(f"- fact number {n} about the user" for n in range(40)), 3)
                .add("Skills", "skill list " * 20, 2)
                .add("Empty", "   ")
                .add("Task rules", "Follow the skill.", 0, required=True)
                .build())
    text, report = build(10_000)
    assert [r["status"] for r in report] == ["included"] * 4
    assert text.index("Be helpful") < text.index("fact number 0") < text.index("skill list") < text.index("Follow the skill")
    text, report = build(200)
    status = {r["section"]: r["status"] for r in report}
    assert status == {"Instructions": "included", "Memory": "trimmed", "Skills": "included", "Task rules": "included"}
    assert "fact number 0" in text and "fact number 39" not in text and "more lines left out to fit the budget]" in text
    assert sum(r["tokens"] for r in report) <= 200
    text, report = build(60)
    assert {r["section"]: r["status"] for r in report}["Memory"] == "dropped"
    assert "Be helpful" in text and "Follow the skill." in text      # required sections always go in


def test_scratchpad_saves_bulk_and_reads_back_parts(tmp_path):
    pad = Scratchpad(tmp_path / "scratch")
    assert pad.names() == [] and pad.notes() == {}
    text = "\n".join(f"line {n}" + (" ERROR timeout" if n == 41 else "") for n in range(1, 101))
    reference = pad.save("r1-logs", text)
    assert "saved to the scratchpad as 'r1-logs': 100 lines" in reference and "line 20" in reference
    assert "line 21" not in reference and estimate(reference) < estimate(text)
    assert pad.read("r1-logs", start_line=40, max_lines=3) == {"lines": "40-42 of 100", "text": "line 40\nline 41 ERROR timeout\nline 42"}
    assert pad.read("r1-logs", query="error") == {"matches": ["41: line 41 ERROR timeout"], "of_lines": 100}
    pad.note("plan", "Read the logs, then the config")
    pad.note("found", "Timeout at line 41")
    assert pad.notes() == {"plan": "Read the logs, then the config", "found": "Timeout at line 41"}
    assert pad.names() == ["r1-logs"]


def test_gate_dedupes_offloads_and_leaves_small_or_failed_results_alone(tmp_path):
    pad = Scratchpad(tmp_path / "scratch")
    gate = ResultGate(pad, limit_chars=1000)
    assert gate.admit("search", "short") == ("short", None)
    medium = "m" * 600
    assert gate.admit("search", medium) == (medium, None)
    text, note = gate.admit("search", medium)
    assert text.startswith("[Identical to the result of an earlier search call") and "not repeated" in note
    big = "\n".join(f"row {n} " + "x" * 40 for n in range(200))
    text, note = gate.admit("notes__dump all", big)
    assert "scratchpad as 'r1-notes-dump-all'" in text and "kept out" in note and len(text) < len(big) / 3
    assert pad.read("r1-notes-dump-all", query="row 199 ")["matches"]
    assert gate.admit("read_file", big + "more")[1] is None   # reads already come in parts
    structured = {"matches": [f"file.md:{n}: renewal" for n in range(300)]}
    text, note = gate.admit("search_files", str(structured), value=structured)
    assert pad.read("r2-search-files", query="file.md:299:")["matches"]   # one item per line, so it can be paged
    failure = "e" * 5000
    assert gate.admit("search", failure, failed=True) == (failure, None)
    assert ResultGate(None, 1000).admit("search", big + "!")[0].endswith(" [truncated]")


def test_gate_treats_results_in_a_resumed_history_as_seen():
    earlier = "z" * 500
    history = [{"role": "user", "content": "go"},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": earlier}]}]
    text, note = ResultGate(None, 8000, history).admit("search", earlier)
    assert text.startswith("[Identical to the result of an earlier step") and note


def test_only_the_tools_a_task_needs_are_offered_when_there_are_too_many():
    async def nothing(arguments):
        return None

    tools = [Tool("read_file", "Read a workspace file", {}, nothing),
             Tool("crm__find_account", "Find a customer account by company name", {}, nothing),
             Tool("crm__list_invoices", "List invoices for an account", {}, nothing),
             Tool("cal__list_events", "List calendar events and meetings for a day", {}, nothing),
             Tool("mail__search", "Search email messages", {}, nothing)]
    assert select_tools(tools, "anything", limit=4, always={"read_file"}) == tools
    chosen = select_tools(tools, "Which meetings are on my calendar tomorrow?", limit=1, always={"read_file"})
    assert [t.name for t in chosen] == ["read_file", "cal__list_events"]
    chosen = select_tools(tools, "Find the Northwind account and its invoices", limit=2, always={"read_file"})
    assert [t.name for t in chosen] == ["read_file", "crm__find_account", "crm__list_invoices"]
    assert [t.name for t in select_tools(tools, "zzz", limit=2, always={"read_file"})] == [
        "read_file", "crm__find_account", "crm__list_invoices"]


async def test_scratch_tools_need_no_approval(tmp_path):
    registry = Registry(None)
    pad = Scratchpad(tmp_path / "s")
    scratch_tools(registry, pad)
    pad.save("r1", "alpha\nbeta\ngamma")
    assert (await registry.execute("read_scratch", {"name": "r1", "start_line": 2, "max_lines": 1}))["text"] == "beta"
    assert await registry.execute("save_note", {"key": "plan", "text": "do it"}) == {"saved": "plan"}
    assert pad.notes() == {"plan": "do it"}
    assert "error" in await registry.execute("read_scratch", {"name": "../etc/passwd"})
