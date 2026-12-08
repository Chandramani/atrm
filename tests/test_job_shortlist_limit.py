"""`atrm jobs shortlist --limit N`: presentation limits. Offline: authored fixture and tmp_path only."""

import hashlib
import json
import socket
import sqlite3
from pathlib import Path

import pytest

import atrm.jobs.cli as jobs_cli
import atrm.jobs.workflow as workflow_module
from atrm import cli
from atrm.jobs.cli import demo
from atrm.jobs.matching import shortlist as rank
from atrm.jobs.store import Store
from atrm.jobs.tools import job_tools
from atrm.jobs.workflow import Workflow
from atrm.tools import Registry, Taint

REPOSITORY = Path(__file__).resolve().parents[1]
FIXTURE = REPOSITORY / 'src/atrm/jobs/fixtures/demo.json'
TOTAL = 7  # active jobs in the demo inventory
BAD_CLI_LIMITS = ('0', '-1', '1.5', 'abc', '', '+2', ' 2 ', '1_0', '٣', '1e2', '0x3', '00', 'True')
BAD_METHOD_LIMITS = (True, False, 0, -3, 1.0, '2', 2.5, [1], b'1', float('inf'), float('nan'))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError('Shortlist limits must not use the network')

    monkeypatch.setattr(socket, 'create_connection', no_network)


@pytest.fixture
def root(tmp_path):
    directory = tmp_path / 'demo'
    demo(directory)
    return directory


def workflow_for(root):
    return Workflow(root / '.atrm/jobs.sqlite', root / 'workspace')


def run_cli(root, capsys, *arguments):
    """Run `atrm jobs ...`; return (exit code, parsed stdout or None when empty, stderr)."""
    capsys.readouterr()
    with pytest.raises(SystemExit) as done:
        cli.main(['--config', str(root / 'atrm.toml'), 'jobs', *arguments])
    captured = capsys.readouterr()
    return done.value.code, json.loads(captured.out) if captured.out else None, captured.err


def tree(directory):
    """Every path below `directory`, with a content digest for files."""
    return {str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            for path in sorted(directory.rglob('*'))}


def stored_state(root):
    """Pipeline, source snapshots, profile and every stored row (jobs, decisions, history...)."""
    database = root / '.atrm/jobs.sqlite'
    with Store(database) as store:
        sources, career = store.sources(), store.get_profile()
    connection = sqlite3.connect(f'file:{database}?mode=ro', uri=True)
    try:
        tables = [row[0] for row in connection.execute(
            "select name from sqlite_master where type = 'table' order by name")]
        rows = {table: connection.execute(f'select * from "{table}"').fetchall() for table in tables}
    finally:
        connection.close()
    return workflow_for(root).pipeline(), sources, career, rows


def without(report, *keys):
    return {key: value for key, value in report.items() if key not in keys}


def selection(limit, total=TOTAL):
    return {'limit': limit, 'total_jobs': total, 'returned_jobs': min(limit, total), 'truncated': total > limit}


# --- no-limit compatibility and untouched surfaces -------------------------------------------

def test_no_limit_methods_keep_report_schema_order_and_byte_identical_export(root):
    workflow = workflow_for(root)
    with Store(root / '.atrm/jobs.sqlite') as store:
        direct = rank(store)
    for report in (workflow.shortlist(), workflow.shortlist(None), workflow.shortlist(limit=None)):
        assert report == direct and list(report) == list(direct) and 'selection' not in report
        assert [job['id'] for job in report['jobs']] == [job['id'] for job in direct['jobs']]
    assert len(direct['jobs']) == TOTAL
    path = root / 'workspace/plain.json'
    assert workflow.export('plain.json') == {'saved': str(path.resolve()), 'jobs': TOTAL}
    saved = json.loads(path.read_text())
    assert saved == direct and list(saved) == list(direct)
    assert workflow.export('plain-none.json', None)['jobs'] == TOTAL
    assert (root / 'workspace/plain-none.json').read_bytes() == path.read_bytes()


def test_no_limit_cli_and_demo_are_unchanged_and_export_is_byte_identical(tmp_path, capsys):
    root = tmp_path / 'demo'
    result = demo(root)
    assert len(result['report']['jobs']) == TOTAL and 'selection' not in result['report']
    assert result['export'] == {'saved': str((root / 'workspace/shortlist.json').resolve()), 'jobs': TOTAL}
    assert json.loads((root / 'workspace/shortlist.json').read_text()) == result['report']

    full = workflow_for(root).shortlist()
    assert run_cli(root, capsys, 'shortlist')[:2] == (0, full)
    code, shown, _ = run_cli(root, capsys, 'shortlist', '--output', 'all.json')
    path = root / 'workspace/all.json'
    assert code == 0 and shown.pop('export') == {'saved': str(path.resolve()), 'jobs': TOTAL}
    assert shown == full and list(shown) == list(full) and 'selection' not in shown
    assert path.read_bytes() == (root / 'workspace/shortlist.json').read_bytes()


async def test_agent_tool_takes_no_arguments_and_returns_the_full_report(root):
    registry = Registry(None)
    job_tools(registry, workflow_for(root))
    tool = registry.tools['jobs_shortlist']
    assert tool.schema.get('properties', {}) == {} and not tool.schema.get('required')
    report = await tool.handler({})
    assert len(report['jobs']) == TOTAL and 'selection' not in report
    with Store(root / '.atrm/jobs.sqlite') as store:
        assert report == rank(store)


# --- slicing ---------------------------------------------------------------------------------

@pytest.mark.parametrize('limit', [1, 3, 6, 7, 8, 50, 10**9])
def test_limit_slices_existing_order_and_keeps_evidence_and_inventory_metadata(root, limit):
    workflow = workflow_for(root)
    full = workflow.shortlist()
    limited = workflow.shortlist(limit)
    returned = min(limit, TOTAL)
    assert limited['jobs'] == full['jobs'][:limit] and len(limited['jobs']) == returned
    assert [job['id'] for job in limited['jobs']] == [job['id'] for job in full['jobs']][:returned]
    for shown, original in zip(limited['jobs'], full['jobs'][:returned], strict=True):
        for key in ('evidence_matches', 'sources', 'constraints', 'verdict', 'stage', 'reason'):
            assert shown[key] == original[key]
        assert set(shown) == set(original)
    assert any(job['evidence_matches'] for job in limited['jobs'])
    chosen = limited['selection']
    assert chosen == {'limit': limit, 'total_jobs': TOTAL, 'returned_jobs': returned, 'truncated': limit < TOTAL}
    assert chosen['truncated'] is (limit < TOTAL)
    assert all(type(chosen[key]) is int for key in ('limit', 'total_jobs', 'returned_jobs'))
    assert without(limited, 'jobs', 'selection') == without(full, 'jobs')
    assert list(limited) == [*full, 'selection']
    # The unlimited view is not affected by a preceding limited one.
    assert workflow.shortlist() == full


@pytest.mark.parametrize('text,limit', [('1', 1), ('7', 7), ('007', 7), ('50', 50)])
def test_cli_limit_matches_the_workflow_view(root, capsys, text, limit):
    code, shown, _ = run_cli(root, capsys, 'shortlist', '--limit', text)
    assert code == 0 and 'export' not in shown
    assert shown == workflow_for(root).shortlist(limit=limit)
    assert shown['selection'] == selection(limit)


def test_incomplete_sources_stay_complete_when_one_job_is_shown(root):
    workflow = workflow_for(root)
    limited = workflow.shortlist(limit=1)
    assert set(limited['incomplete_sources']) == {'public-provider-demo', 'unavailable-provider-demo'}
    assert limited['discovery_status'] == 'incomplete'
    assert limited['sources'] == workflow.shortlist()['sources']


def test_total_counts_active_jobs_only_and_archived_metadata_stays_complete(root):
    workflow = workflow_for(root)
    rejected = workflow.shortlist()['jobs'][0]['id']
    workflow.mark(rejected, 'rejected', 'Not for me')
    full = workflow.shortlist()
    assert len(full['jobs']) == 6 and full['archived_jobs'] == 1
    two, six = workflow.shortlist(limit=2), workflow.shortlist(limit=6)
    assert two['selection'] == {'limit': 2, 'total_jobs': 6, 'returned_jobs': 2, 'truncated': True}
    assert two['jobs'] == full['jobs'][:2] and rejected not in {job['id'] for job in two['jobs']}
    assert six['selection'] == {'limit': 6, 'total_jobs': 6, 'returned_jobs': 6, 'truncated': False}
    assert six['selection']['truncated'] is False and six['jobs'] == full['jobs']
    for limited in (two, six):
        assert limited['archived_jobs'] == 1
        assert without(limited, 'jobs', 'selection') == without(full, 'jobs')


# --- empty inventories -----------------------------------------------------------------------

def test_empty_shortlists_report_zero_selection_and_unchanged_discovery_status(tmp_path):
    packet = json.loads(FIXTURE.read_text())
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    (workspace / 'career.json').write_text(json.dumps(packet['profile']))
    workflow = Workflow(tmp_path / '.atrm/jobs.sqlite', workspace)
    workflow.set_profile('career.json')
    empty = {'limit': 4, 'total_jobs': 0, 'returned_jobs': 0, 'truncated': False}

    full, limited = workflow.shortlist(), workflow.shortlist(4)
    assert limited['jobs'] == [] and limited['selection'] == empty
    assert without(limited, 'selection') == full and limited['discovery_status'] == 'not_started'

    expired = next(source for source in packet['sources'] if source['status'] == 'expired')
    (workspace / 'expired.json').write_text(json.dumps(expired))
    workflow.import_snapshot('expired.json')
    full, limited = workflow.shortlist(), workflow.shortlist(4)
    assert full['jobs'] == [] and limited['jobs'] == [] and limited['selection'] == empty
    assert without(limited, 'selection') == full and limited['discovery_status'] == 'incomplete'
    assert workflow.export('empty.json', limit=4)['jobs'] == 0
    assert json.loads((workspace / 'empty.json').read_text()) == limited


def test_limit_on_a_brand_new_database_behaves_like_the_unlimited_call(tmp_path):
    def attempt(directory, **arguments):
        (directory / 'workspace').mkdir(parents=True)
        workflow = Workflow(directory / '.atrm/jobs.sqlite', directory / 'workspace')
        try:
            return 'report', workflow.shortlist(**arguments)
        except Exception as exc:  # noqa: BLE001 - parity with whatever the unlimited call does
            return 'error', (type(exc), str(exc))

    plain = attempt(tmp_path / 'plain')
    limited = attempt(tmp_path / 'limited', limit=2)
    assert limited[0] == plain[0]
    if plain[0] == 'error':
        assert limited[1] == plain[1]
    else:
        assert limited[1].pop('selection') == {'limit': 2, 'total_jobs': 0, 'returned_jobs': 0, 'truncated': False}
        assert limited[1] == plain[1]


# --- displayed/exported consistency ----------------------------------------------------------

@pytest.mark.parametrize('limit', [3, 7, 50])
def test_cli_export_saves_exactly_what_is_printed(root, capsys, limit):
    name = f'shortlists/top{limit}.json'  # limit 3 is the documented example path
    code, shown, _ = run_cli(root, capsys, 'shortlist', '--limit', str(limit), '--output', name)
    path = root / 'workspace' / name
    saved = json.loads(path.read_text())
    assert code == 0 and shown.pop('export') == {'saved': str(path.resolve()), 'jobs': min(limit, TOTAL)}
    assert saved == shown and list(saved) == list(shown) and 'export' not in saved
    assert saved['jobs'] == workflow_for(root).shortlist()['jobs'][:limit]
    assert saved['selection'] == selection(limit)
    assert path.stat().st_mode & 0o777 == 0o600
    assert name in Taint(root / '.atrm/taint.json').strict_marked


@pytest.mark.parametrize('arguments', [('--limit', '3', '--output', 'once.json'), ('--output', 'once.json'),
                                       ('--limit', '3')])
def test_cli_computes_the_report_once(root, capsys, monkeypatch, arguments):
    calls = []
    original = workflow_module.shortlist

    def counting(store):
        calls.append(1)
        return original(store)

    monkeypatch.setattr(workflow_module, 'shortlist', counting)
    assert run_cli(root, capsys, 'shortlist', *arguments)[0] == 0
    assert len(calls) == 1


def test_cli_and_file_agree_even_if_the_ranking_changes_between_calls(root, capsys, monkeypatch):
    original = workflow_module.shortlist
    seen = []

    def drifting(store):
        report = original(store)
        seen.append(1)
        if len(seen) > 1:
            report['jobs'] = list(reversed(report['jobs']))
        return report

    monkeypatch.setattr(workflow_module, 'shortlist', drifting)
    code, shown, _ = run_cli(root, capsys, 'shortlist', '--limit', '2', '--output', 'drift.json')
    assert code == 0
    assert json.loads((root / 'workspace/drift.json').read_text()) == without(shown, 'export')


# --- export safeguards -----------------------------------------------------------------------

def test_method_export_matches_limited_view_and_keeps_safeguards(root, tmp_path):
    workflow = workflow_for(root)
    path = root / 'workspace/nested/top2.json'
    assert workflow.export('nested/top2.json', limit=2) == {'saved': str(path.resolve()), 'jobs': 2}
    assert json.loads(path.read_text()) == workflow.shortlist(2)
    assert workflow.export('positional.json', 2)['jobs'] == 2
    assert (root / 'workspace/positional.json').read_bytes() == path.read_bytes()
    for name in ('nested/top2.json', 'positional.json'):
        assert (root / 'workspace' / name).stat().st_mode & 0o777 == 0o600
        assert name in Taint(root / '.atrm/taint.json').strict_marked

    outside = tmp_path / 'outside.json'
    outside.write_text('{"mine": true}')
    (root / 'workspace/escape').symlink_to(outside)
    taint = (root / '.atrm/taint.json').read_text()
    for name in ('../x.json', str(outside), 'escape', '.hidden/out.json'):
        with pytest.raises(ValueError, match='inside the workspace'):
            workflow.export(name, limit=2)
    assert outside.read_text() == '{"mine": true}'
    assert not (root / 'x.json').exists() and not (root / 'workspace/.hidden').exists()
    assert (root / '.atrm/taint.json').read_text() == taint


def test_cli_escape_with_limit_fails_like_the_unlimited_form_and_writes_nothing(root, capsys):
    before = tree(root.parent)
    plain = run_cli(root, capsys, 'shortlist', '--output', '../x.json')
    limited = run_cli(root, capsys, 'shortlist', '--limit', '2', '--output', '../x.json')
    assert plain[0] not in (0, None) and limited[0] == plain[0]
    assert limited[1] is None and 'inside the workspace' in limited[2]
    assert tree(root.parent) == before


# --- invalid limits --------------------------------------------------------------------------

@pytest.mark.parametrize('value', BAD_CLI_LIMITS)
def test_cli_rejects_invalid_limits_before_creating_state_or_files(tmp_path, capsys, monkeypatch, value):
    monkeypatch.chdir(tmp_path)
    forms = [[f'--limit={value}', '--output', 'out.json'], ['--output', 'out.json', f'--limit={value}']]
    if not value.startswith('-'):  # the separated option-like form is covered below
        forms.append(['--limit', value, '--output', 'out.json'])
    for form in forms:
        code, shown, errors = run_cli(tmp_path, capsys, 'shortlist', *form)
        assert code == 2 and shown is None
        assert '--limit' in errors and 'Traceback' not in errors
        assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('form', [['--limit', '-1'], ['--limit'], ['--limit', '--output', 'out.json']])
def test_cli_rejects_option_like_or_missing_limit_values(tmp_path, capsys, monkeypatch, form):
    monkeypatch.chdir(tmp_path)
    code, shown, _ = run_cli(tmp_path, capsys, 'shortlist', *form)
    assert code == 2 and shown is None
    assert list(tmp_path.iterdir()) == []


def test_invalid_cli_limit_never_constructs_a_workflow(tmp_path, capsys, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('Workflow must not be built for an invalid --limit')

    monkeypatch.setattr(jobs_cli, 'Workflow', forbidden)
    monkeypatch.chdir(tmp_path)
    assert run_cli(tmp_path, capsys, 'shortlist', '--limit', '0')[0] == 2


def test_invalid_cli_limit_leaves_a_populated_project_byte_identical(root, capsys):
    database = root / '.atrm/jobs.sqlite'
    before, modified = tree(root), database.stat().st_mtime_ns
    for value in BAD_CLI_LIMITS:
        code, shown, _ = run_cli(root, capsys, 'shortlist', f'--limit={value}', '--output', 'bad/out.json')
        assert code == 2 and shown is None
    assert tree(root) == before and database.stat().st_mtime_ns == modified


@pytest.mark.parametrize('value', BAD_METHOD_LIMITS, ids=repr)
def test_methods_reject_invalid_limits_before_any_state_exists(tmp_path, value):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    workflow = Workflow(tmp_path / '.atrm/jobs.sqlite', workspace)
    for call in (lambda: workflow.shortlist(value), lambda: workflow.shortlist(limit=value),
                 lambda: workflow.export('nested/out.json', limit=value),
                 lambda: workflow.export('../outside.json', value)):  # the limit is checked before the path
        with pytest.raises(ValueError, match='positive integer'):
            call()
    assert not (tmp_path / '.atrm').exists() and list(workspace.iterdir()) == []
    assert not (tmp_path / 'outside.json').exists()
    assert workflow.taint.marked == set() and workflow.taint.strict_marked == set()


@pytest.mark.parametrize('value', BAD_METHOD_LIMITS, ids=repr)
def test_methods_reject_invalid_limits_without_touching_a_populated_project(root, value):
    workflow = workflow_for(root)
    workflow.mark(workflow.shortlist()['jobs'][0]['id'], 'interested', 'Relevant search experience')
    before, files = stored_state(root), tree(root)
    with pytest.raises(ValueError, match='positive integer'):
        workflow.shortlist(value)
    with pytest.raises(ValueError, match='positive integer'):
        workflow.export('nested/out.json', value)
    assert stored_state(root) == before and tree(root) == files
    assert 'nested/out.json' not in workflow.taint.marked
    assert workflow.taint.strict_marked == Taint(root / '.atrm/taint.json').strict_marked


# --- no mutation -----------------------------------------------------------------------------

def test_limited_views_leave_decisions_history_profile_and_snapshots_unchanged(root, capsys):
    workflow = workflow_for(root)
    ranked = workflow.shortlist()['jobs']
    # One decision inside and one outside every truncated window used below.
    inside, outside = ranked[0]['id'], ranked[-1]['id']
    workflow.mark(inside, 'interested', 'Relevant search experience')
    workflow.mark(outside, 'applied', 'I applied separately')
    full, before = workflow.shortlist(), stored_state(root)
    assert len(before[3]['decisions']) == 2
    inputs = {path.name: path.read_bytes() for path in (root / 'workspace').glob('source-*.json')}
    inputs['career.json'] = (root / 'workspace/career.json').read_bytes()
    database = hashlib.sha256((root / '.atrm/jobs.sqlite').read_bytes()).hexdigest()

    for limit in (1, 2, 7, 50):
        assert workflow.shortlist(limit)['jobs'] == full['jobs'][:limit]
        workflow.export(f'views/top-{limit}.json', limit=limit)
    assert run_cli(root, capsys, 'shortlist', '--limit', '2', '--output', 'views/cli.json')[0] == 0
    assert run_cli(root, capsys, 'shortlist', '--limit', '1')[0] == 0

    assert stored_state(root) == before and workflow.shortlist() == full
    assert hashlib.sha256((root / '.atrm/jobs.sqlite').read_bytes()).hexdigest() == database
    for name, content in inputs.items():
        assert (root / 'workspace' / name).read_bytes() == content
    stages = {job['id']: (job['stage'], job['reason']) for job in workflow.pipeline()['jobs']}
    assert stages[inside] == ('interested', 'Relevant search experience')
    assert stages[outside] == ('applied', 'I applied separately')
    assert len(stages) == TOTAL
    assert {job['id']: job['stage'] for job in full['jobs']}[inside] == 'interested'


# --- documentation ---------------------------------------------------------------------------

def test_job_search_guide_documents_limit_examples_selection_and_collection_distinction():
    guide = (REPOSITORY / 'docs/job-search.md').read_text()
    assert 'atrm jobs shortlist --limit 3\n' in guide
    assert 'atrm jobs shortlist --limit 3 --output shortlists/top3.json' in guide
    for field in ('`selection`', '`limit`', '`total_jobs`', '`returned_jobs`', '`truncated`'):
        assert field in guide
    assert '](job-collection.md)' in guide and (REPOSITORY / 'docs/job-collection.md').is_file()
    lowered = guide.casefold()
    for word in ('presentation', 'requests', 'pages', 'records', 'rerank'):
        assert word in lowered


# --- independent additions: argparse forms, inactive jobs, overwrites, text and int subclasses ---

@pytest.mark.parametrize('arguments,limit', [
    (('--limit', '2', '--limit', '5'), 5),  # a repeated option keeps the last value
    (('--limit', '5', '--limit=2'), 2),
    (('--lim', '3'), 3),  # the unambiguous argparse abbreviation is the same option
])
def test_cli_repeated_or_abbreviated_limit_is_one_validated_option(root, capsys, arguments, limit):
    code, shown, _ = run_cli(root, capsys, 'shortlist', *arguments, '--output', 'forms.json')
    assert code == 0 and shown.pop('export')['jobs'] == limit
    assert shown == workflow_for(root).shortlist(limit) and shown['selection'] == selection(limit)
    assert json.loads((root / 'workspace/forms.json').read_text()) == shown


@pytest.mark.parametrize('arguments', [('--limit', '2', '--limit', '0'), ('--limit', '0', '--limit', '2'),
                                       ('--lim', '0'), ('--lim=-1',)])
def test_cli_rejects_any_invalid_occurrence_of_a_repeated_or_abbreviated_limit(root, capsys, arguments):
    before = tree(root)
    code, shown, errors = run_cli(root, capsys, 'shortlist', *arguments, '--output', 'forms.json')
    assert code == 2 and shown is None and '--limit' in errors
    assert tree(root) == before


@pytest.mark.parametrize('command', [('pipeline',), ('profile',), ('mark', 'some-id', 'interested')])
def test_limit_is_only_a_shortlist_option(root, capsys, command):
    before = tree(root)
    code, shown, errors = run_cli(root, capsys, *command, '--limit', '2')
    assert code == 2 and shown is None and 'Traceback' not in errors
    assert tree(root) == before


def test_closed_and_expired_jobs_are_outside_the_total_but_stay_in_inventory_metadata(root):
    workflow = workflow_for(root)
    closed = workflow.shortlist()['jobs'][1]['id']
    workflow.mark(closed, 'closed', 'Posting was withdrawn')
    lapsed = {'version': 1, 'source': 'himalayas-lapsed', 'kind': 'himalayas', 'status': 'ok',
              'retrieved_at': '2026-12-07T10:00:00Z', 'evidence_type': 'authored_fixture',
              'jobs': [{'url': 'https://himalayas.example/jobs/lapsed-1', 'title': 'Senior AI Engineer',
                        'company': 'Lapsed Example Co', 'description': 'Build search systems.',
                        'provider': 'himalayas', 'provider_job_id': 'lapsed-1',
                        'expires_at': '2020-01-01T00:00:00Z', 'closed': False}]}
    (root / 'workspace/lapsed.json').write_text(json.dumps(lapsed))
    workflow.import_snapshot('lapsed.json')

    full = workflow.shortlist()
    active = TOTAL - 1
    assert len(full['jobs']) == active and full['archived_jobs'] == 1 and full['expired_jobs'] == 1
    assert len(workflow.pipeline()['jobs']) == TOTAL + 1  # the inventory still holds both inactive jobs
    for limit in (1, active, active + 2):
        limited = workflow.shortlist(limit)
        assert limited['selection'] == selection(limit, active)
        assert limited['jobs'] == full['jobs'][:limit]
        assert closed not in {job['id'] for job in limited['jobs']}
        assert all('Lapsed Example Co' not in job['companies'] for job in limited['jobs'])
        assert (limited['archived_jobs'], limited['expired_jobs']) == (1, 1)
        assert without(limited, 'jobs', 'selection') == without(full, 'jobs')
        assert 'himalayas-lapsed' in {source['source'] for source in limited['sources']}


def test_decisions_between_limited_views_move_the_window_without_reranking(root, capsys):
    workflow = workflow_for(root)
    before = [job['id'] for job in workflow.shortlist()['jobs']]
    assert [job['id'] for job in run_cli(root, capsys, 'shortlist', '--limit', '2')[1]['jobs']] == before[:2]
    workflow.mark(before[0], 'rejected', 'Not for me')
    code, shown, _ = run_cli(root, capsys, 'shortlist', '--limit', '2')
    # The remaining jobs keep their relative order; the window simply starts at the next one.
    assert code == 0 and [job['id'] for job in shown['jobs']] == before[1:3]
    assert shown['selection'] == selection(2, TOTAL - 1) and shown['archived_jobs'] == 1


@pytest.mark.parametrize('by_cli', [True, False], ids=['cli', 'method'])
def test_limited_export_replaces_a_larger_existing_file_and_restores_private_mode(root, capsys, by_cli):
    workflow = workflow_for(root)
    path = root / 'workspace/again.json'
    workflow.export('again.json')
    larger = path.read_bytes()
    path.chmod(0o644)
    if by_cli:
        assert run_cli(root, capsys, 'shortlist', '--limit', '1', '--output', 'again.json')[0] == 0
    else:
        assert workflow.export('again.json', limit=1) == {'saved': str(path.resolve()), 'jobs': 1}
    expected = workflow.shortlist(limit=1)
    content = path.read_bytes()
    assert len(content) < len(larger)
    # Exact bytes: valid JSON, no stale tail from the previous larger report, one trailing newline.
    assert content == (json.dumps(expected, indent=2, ensure_ascii=False) + '\n').encode()
    assert path.stat().st_mode & 0o777 == 0o600
    assert 'again.json' in Taint(root / '.atrm/taint.json').strict_marked
    # A later unlimited export to the same path grows back to the complete report.
    workflow.export('again.json')
    assert path.read_bytes() == larger


def test_non_ascii_text_round_trips_identically_through_view_and_file(root, capsys):
    workflow = workflow_for(root)
    reason = 'Zürich – 東京 équipe ✓'
    top = workflow.shortlist()['jobs'][0]['id']
    workflow.mark(top, 'interested', reason)
    code, shown, _ = run_cli(root, capsys, 'shortlist', '--limit', '1', '--output', 'unicode.json')
    assert code == 0 and shown['jobs'][0]['id'] == top and shown['jobs'][0]['reason'] == reason
    raw = (root / 'workspace/unicode.json').read_text(encoding='utf-8')
    assert reason in raw and '\\u' not in raw  # stored as readable text, not escapes
    assert json.loads(raw) == without(shown, 'export')
    assert json.loads(raw) == workflow.shortlist(limit=1)


class Count(int):
    """An int subclass: like bool, it must not be treated differently by the two public methods."""


@pytest.mark.parametrize('value', [Count(2), Count(0), Count(-1)], ids=['Count(2)', 'Count(0)', 'Count(-1)'])
def test_int_subclass_limits_are_handled_the_same_by_shortlist_and_export(root, value):
    workflow = workflow_for(root)
    before, files = stored_state(root), tree(root)

    def outcome(call):
        try:
            return 'report', call()
        except ValueError as exc:
            return 'error', str(exc)

    viewed = outcome(lambda: workflow.shortlist(value))
    exported = outcome(lambda: workflow.export('subclass.json', limit=value))
    assert viewed[0] == exported[0]
    if viewed[0] == 'error':
        assert viewed[1] == exported[1] and 'positive integer' in viewed[1]
        assert tree(root) == files
    else:
        assert int(value) >= 1  # a nonpositive count is never accepted, whatever its type
        chosen = viewed[1]['selection']
        assert chosen == selection(int(value)) and type(chosen['limit']) is int
        assert json.loads((root / 'workspace/subclass.json').read_text()) == viewed[1]
    assert stored_state(root) == before
