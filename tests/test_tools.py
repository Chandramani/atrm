from unittest.mock import AsyncMock

import pytest

from atrm.tools import Registry, encode_result, local_tools


@pytest.fixture
def tools(tmp_path):
    workspace = tmp_path / "workspace"
    registry = Registry(AsyncMock(return_value=True))
    local_tools(registry, workspace)
    (workspace / "notes").mkdir()
    (workspace / "notes" / "monday.md").write_text("Renewal call Thursday 3pm\nBlocked on legal\n")
    (workspace / "ideas.md").write_text("Write a post\nCall Priya about the renewal\n")
    (workspace / ".secret").write_text("renewal token")
    return registry, workspace


async def test_path_traversal_symlinks_and_hidden_files(tools, tmp_path):
    registry, workspace = tools
    (tmp_path / "outside").write_text("renewal outside")
    (workspace / "link").symlink_to(tmp_path / "outside")
    for path in ("../outside", str(tmp_path / "outside"), "link", ".secret"):
        assert "error" in await registry.execute("read_file", {"path": path})
    found = await registry.execute("search_files", {"query": "renewal"})
    assert all(not m.startswith(("link", ".secret")) for m in found["matches"]) and len(found["matches"]) == 2
    assert "link" not in await registry.execute("list_files", {"recursive": True})


async def test_list_search_and_read_in_parts(tools):
    registry, workspace = tools
    assert await registry.execute("list_files", {}) == ["ideas.md", "notes/"]
    assert await registry.execute("list_files", {"recursive": True}) == ["ideas.md", "notes/monday.md"]
    import os
    os.utime(workspace / "ideas.md", (1_800_000_000, 1_800_000_000))
    os.utime(workspace / "notes/monday.md", (1_700_000_000, 1_700_000_000))
    newest, older = await registry.execute("list_files", {"recursive": True, "details": True})
    assert newest.startswith("ideas.md  (42 bytes, changed 20") and older.startswith("notes/monday.md  (")
    assert len(await registry.execute("list_files", {"details": True})) == 1                    # only this folder's files
    found = await registry.execute("search_files", {"query": "RENEWAL"})
    assert found["matches"] == ["ideas.md:2: Call Priya about the renewal", "notes/monday.md:1: Renewal call Thursday 3pm"]
    assert (await registry.execute("search_files", {"query": "RENEWAL", "case_sensitive": True}))["matches"] == []
    assert (await registry.execute("search_files", {"query": r"\d+pm", "regex": True, "path": "notes"}))["matches"] == [
        "notes/monday.md:1: Renewal call Thursday 3pm"]
    assert (await registry.execute("search_files", {"query": "monday"}))["matches"] == ["notes/monday.md: (the file name matches)"]
    (workspace / "long.txt").write_text("\n".join(f"line {n}" for n in range(1, 11)))
    part = await registry.execute("read_file", {"path": "long.txt", "start_line": 3, "max_lines": 4})
    assert part["text"] == "line 3\nline 4\nline 5\nline 6"
    assert part["lines"] == "3-6 of 10. Call again with start_line=7 for the rest."
    assert (await registry.execute("read_file", {"path": "long.txt", "start_line": 9}))["lines"] == "9-10 of 10."


async def test_write_append_and_edit(tools):
    registry, workspace = tools
    await registry.execute("write_file", {"path": "briefs/today.md", "content": "One\n"})
    await registry.execute("append_file", {"path": "briefs/today.md", "content": "Two\n"})
    assert (workspace / "briefs/today.md").read_text() == "One\nTwo\n"
    assert await registry.execute("edit_file", {"path": "briefs/today.md", "old_text": "Two", "new_text": "2"}) == {
        "edited": "briefs/today.md"}
    assert (workspace / "briefs/today.md").read_text() == "One\n2\n"
    (workspace / "twice.md").write_text("a a")
    assert "matches 2 times" in (await registry.execute("edit_file", {"path": "twice.md", "old_text": "a", "new_text": "b"}))["error"]
    assert "matches 0 times" in (await registry.execute("edit_file", {"path": "twice.md", "old_text": "z", "new_text": "b"}))["error"]
    assert "exceeds" in (await registry.execute("write_file", {"path": "big", "content": "x" * 100_001}))["error"]


async def test_pdf_text_is_read(tools):
    pytest.importorskip("pypdf")
    registry, workspace = tools
    stream = b"BT /F1 12 Tf 72 720 Td (Quarterly renewal plan) Tj ET"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    body, offsets = b"%PDF-1.4\n", []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(body)
    body += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    body += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    (workspace / "plan.pdf").write_bytes(body)
    assert "Quarterly renewal plan" in (await registry.execute("read_file", {"path": "plan.pdf"}))["text"]
    assert (await registry.execute("search_files", {"query": "quarterly"}))["matches"][0].startswith("plan.pdf:")


def test_results_are_sent_as_text_and_capped():
    assert encode_result("plain") == "plain"
    assert encode_result({"a": 1}) == '{"a": 1}'
    assert encode_result("x" * 400_001).endswith(" [truncated]")


async def test_rejected_paths_keep_their_observed_error_text(tools):
    registry, _ = tools
    for name in ("read_file", "write_file", "edit_file"):
        arguments = {"path": "../x", "content": "x", "old_text": "a", "new_text": "b"}
        arguments = {k: v for k, v in arguments.items() if k in registry.tools[name].schema["properties"]}
        assert await registry.execute(name, arguments) == {"error": "ValueError: Path escapes workspace"}
    assert await registry.execute("read_file", {"path": ".secret"}) == {"error": "ValueError: Hidden paths are not accessible"}
