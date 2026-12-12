"""Developer checks: revisioned edits return the committed revision; failed commits keep state."""

import os
import stat
from unittest.mock import AsyncMock

import pytest

from atrm.tools import Registry, Taint, local_tools


@pytest.fixture
def setup(tmp_path):
    root = tmp_path / 'workspace'
    root.mkdir()
    (root / 'note.txt').write_bytes(b'one\ntwo\n')
    registry = Registry(AsyncMock(return_value=True), taint=Taint(tmp_path / 'taint.json'))
    local_tools(registry, root)
    return registry, root


async def observe(registry, path='note.txt'):
    result = await registry.execute('read_file', {'path': path})
    assert 'error' not in result
    return result['observation']


@pytest.mark.parametrize('tool,arguments,key', [
    ('write_file', {'content': 'new'}, 'written'),
    ('append_file', {'content': 'new'}, 'appended'),
    ('edit_file', {'old_text': 'one', 'new_text': 'uno'}, 'edited'),
])
async def test_revisioned_edit_returns_new_revision(setup, tool, arguments, key):
    registry, _ = setup
    before = await observe(registry)
    result = await registry.execute(tool, {'path': 'note.txt', 'expected_revision': before, **arguments})
    assert result[key] == 'note.txt'
    revision = result['revision']
    assert revision['sha256'] != before['sha256']
    current = await observe(registry)
    assert {k: revision[k] for k in ('kind', 'workspace', 'path', 'sha256', 'scope')} == \
        {k: current[k] for k in ('kind', 'workspace', 'path', 'sha256', 'scope')}
    # The returned revision chains directly into the next conditional edit; the old one is stale.
    chained = await registry.execute('append_file', {'path': 'note.txt', 'content': '!',
                                                     'expected_revision': revision})
    assert 'error' not in chained
    stale = await registry.execute('append_file', {'path': 'note.txt', 'content': '!',
                                                   'expected_revision': revision})
    assert 'Stale revision' in stale['error']


async def test_legacy_result_shape_unchanged(setup):
    registry, _ = setup
    assert await registry.execute('write_file', {'path': 'note.txt', 'content': 'x'}) == {'written': 'note.txt'}


@pytest.mark.parametrize('revisioned', [True, False])
async def test_failed_ownership_keeps_mode_and_taint(setup, monkeypatch, revisioned):
    registry, root = setup
    target = root / 'note.txt'
    target.chmod(0o640)
    extra = {'expected_revision': await observe(registry)} if revisioned else {}
    registry.taint.touch('outside')
    taint_before = vars(registry.taint).copy()
    real_stat = os.stat
    before = (target.read_bytes(), stat.S_IMODE(real_stat(target).st_mode), real_stat(target).st_mtime_ns)

    def foreign_owner(path, *args, **kwargs):
        info = real_stat(path, *args, **kwargs)
        if os.fspath(path) == os.fspath(target.resolve()):
            values = list(info)
            values[stat.ST_UID] = info.st_uid + 1
            return os.stat_result(values)
        return info

    def refuse(*args, **kwargs):
        raise PermissionError('Operation not permitted')

    monkeypatch.setattr('atrm.revisions.os.stat', foreign_owner)
    monkeypatch.setattr('atrm.revisions.os.chown', refuse)
    result = await registry.execute('write_file', {'path': 'note.txt', 'content': 'new', **extra})
    monkeypatch.undo()
    assert 'ownership' in result['error']
    assert (target.read_bytes(), stat.S_IMODE(os.stat(target).st_mode), os.stat(target).st_mtime_ns) == before
    assert vars(registry.taint) == taint_before
    assert not list(root.glob('.atrm-write-*'))
