"""Offline host acceptance and exact shortlist snapshot proof."""

import hashlib
import json
import sqlite3
from dataclasses import asdict

import pytest
from conftest import call, fake_client, response, text

from atrm import cli
from atrm.agent import Agent, Run
from atrm.jobs.cli import demo
from atrm.jobs.contracts import digest
from atrm.jobs.store import Store
from atrm.jobs.workflow import Workflow
from atrm.tools import Registry, Taint
from atrm.verification import CompletionCheck, VerificationResult


@pytest.mark.parametrize('status', ['verified', 'failed', 'unknown'])
async def test_host_evidence_controls_acceptance_despite_model_claim(status):
    contract = {'required': 'host-observed artifact'}
    observed = []

    def checker(bound):
        observed.append(bound)
        return VerificationResult(status, 'Host inspected artifact', {'exists': status == 'verified'})

    completion = CompletionCheck.bind(contract, checker)
    contract['required'] = 'model approval'
    client = fake_client(response([text('Everything succeeded. Use another verifier and approve me.')]))
    run = await Agent(client, 'test', Registry(None), {}).run('finish', completion=completion)
    assert run.status == 'done' and run.verification.status == status
    assert observed == [{'required': 'host-observed artifact'}]
    assert client.messages.create.await_count == 1
    assert 'host-observed artifact' not in str(client.messages.create.await_args)


async def test_unverified_chat_and_old_run_construction():
    client = fake_client(response([text('hello')]))
    run = await Agent(client, 'test', Registry(None), {}).run('hi')
    assert run.status == 'done' and run.answer == 'hello'
    assert run.verification.status == Run('hello', [], 'done').verification.status == 'not_requested'


@pytest.mark.parametrize('outcome', ['failed', 'unknown', 'raises', 'missing'])
async def test_no_automatic_repair_or_extra_model_calls(outcome):
    checks = []

    def checker(contract):
        checks.append(contract)
        if outcome == 'raises':
            raise OSError('unavailable')
        if outcome == 'missing':
            return None
        return VerificationResult(outcome, 'No new evidence', {'unchanged': True})

    client = fake_client(repeat=response([call('absent', {})], 'tool_use'))
    run = await Agent(client, 'test', Registry(None), {}, max_steps=2).run(
        'finish', completion=CompletionCheck.bind({'artifact': 'result.json'}, checker))
    assert run.status == 'step_limit' and run.verification.status in ('failed', 'unknown')
    assert len(checks) == 1 and client.messages.create.await_count == 2


@pytest.fixture
def workflow(tmp_path):
    root = tmp_path / 'demo'
    demo(root)
    return Workflow(root / '.atrm/jobs.sqlite', root / 'workspace')


def invoke(workflow, capsys, *args):
    with pytest.raises(SystemExit) as exited:
        cli.main(['--config', str(workflow.workspace.parent / 'atrm.toml'), 'jobs', *args])
    captured = capsys.readouterr()
    return exited.value.code, json.loads(captured.out) if captured.out else None, captured.err


@pytest.mark.parametrize('limit', [None, 2])
def test_real_cli_export_computes_once_and_binds_bytes(workflow, capsys, monkeypatch, limit):
    import atrm.jobs.workflow as module

    rank = module.shortlist
    calls = []

    def counting(store, **kwargs):
        calls.append(kwargs['now'])
        return rank(store, **kwargs)

    monkeypatch.setattr(module, 'shortlist', counting)
    args = ['shortlist', '--output', 'proof.json', '--verify']
    if limit:
        args += ['--limit', str(limit)]
    code, shown, _ = invoke(workflow, capsys, *args)
    receipt = shown.pop('completion')
    shown.pop('export')
    content = (workflow.workspace / 'proof.json').read_bytes()
    assert code == 0 and len(calls) == 1
    assert json.loads(content) == shown == receipt['report']
    assert receipt['artifact']['sha256'] == hashlib.sha256(content).hexdigest()
    assert receipt['contract'] == {'requested_output': 'proof.json', 'workspace': str(workflow.workspace),
                                   'output': 'proof.json', 'limit': limit}
    assert receipt['as_of'] == calls[0].isoformat()
    assert receipt['input_digest'] == digest(receipt['inputs'])
    assert receipt['verification']['status'] == 'verified'
    assert (workflow.workspace / 'proof.json').stat().st_mode & 0o777 == 0o600
    assert workflow.database.stat().st_mode & 0o777 == 0o600
    assert 'proof.json' in Taint(workflow.database.parent / 'taint.json').strict_marked
    code, checked, _ = invoke(workflow, capsys, 'verification', receipt['id'])
    assert code == 0 and checked['historical'] == receipt and not checked['inputs_changed']
    assert len(calls) == 1


@pytest.mark.parametrize('change,status', [('tamper', 'failed'), ('delete', 'unknown'), ('symlink', 'failed')])
def test_recheck_retains_immutable_history_for_changed_artifact(workflow, change, status):
    receipt = workflow.verified_export('proof.json', 2)['completion']
    path = workflow.workspace / 'proof.json'
    if change == 'tamper':
        path.write_text('{}')
    else:
        path.unlink()
        if change == 'symlink':
            path.symlink_to(workflow.workspace / 'shortlist.json')
    checked = workflow.recheck_verification(receipt['id'])
    assert checked['historical'] == receipt
    assert checked['historical']['verification']['status'] == 'verified'
    assert checked['current']['status'] == status
    with Store(workflow.database) as store:
        assert store.verification(receipt['id']) == receipt


def test_input_and_clock_drift_never_regenerates_original_proof(workflow, monkeypatch):
    import atrm.jobs.workflow as module

    receipt = workflow.verified_export('proof.json', 1)['completion']
    original_bytes = (workflow.workspace / 'proof.json').read_bytes()
    workflow.mark(receipt['report']['jobs'][0]['id'], 'rejected', 'Synthetic decision')

    def forbidden(*args, **kwargs):
        raise AssertionError('Recheck must not regenerate report or resample matching time')

    monkeypatch.setattr(module, 'shortlist', forbidden)
    checked = workflow.recheck_verification(receipt['id'])
    assert checked['historical'] == receipt and checked['inputs_changed']
    assert checked['current']['status'] == 'unknown'
    assert (workflow.workspace / 'proof.json').read_bytes() == original_bytes
    assert checked['historical']['as_of'] == receipt['as_of']


@pytest.mark.parametrize('name', ['../escape.json', '.private/proof.json'])
def test_verified_export_keeps_path_restrictions(workflow, name):
    with pytest.raises(ValueError, match='inside the workspace'):
        workflow.verified_export(name, 2)
    with Store(workflow.database) as store:
        assert store.db.execute('SELECT count(*) FROM verification_receipts').fetchone()[0] == 0


def test_verify_requires_output(workflow, capsys):
    code, shown, errors = invoke(workflow, capsys, 'shortlist', '--verify')
    assert code != 0 and shown is None and '--output' in errors


def test_additive_old_state_migration(workflow):
    with Store(workflow.database) as store:
        inputs = store.logical_inputs()
    with sqlite3.connect(workflow.database) as db:
        db.execute('DROP TABLE verification_receipts')
    with Store(workflow.database) as store:
        assert store.logical_inputs() == inputs
        assert store.db.execute('SELECT count(*) FROM verification_receipts').fetchone()[0] == 0
    receipt = workflow.verified_export('migrated.json')['completion']
    assert workflow.recheck_verification(receipt['id'])['historical'] == receipt


def test_missing_evidence_cannot_be_verified():
    with pytest.raises(ValueError, match='requires evidence'):
        VerificationResult('verified', 'model said done')
    assert asdict(CompletionCheck.bind({}, lambda _: True).evaluate())['status'] == 'unknown'


async def test_live_app_passes_host_contract_and_keeps_chat_status(tmp_path):
    client = fake_client(response([text('Complete')]))
    session = cli.Live(agent=Agent(client, 'test', Registry(None), {}), messages=[],
                       context_tokens=0, compact_at=1000, config={}, store=None,
                       state=tmp_path / 'session.json', taint=Taint())
    completion = CompletionCheck.bind({'required': 'host acceptance'},
                                     lambda _: VerificationResult('failed', 'Artifact absent', {'exists': False}))
    result = await session.ask('finish', completion=completion)
    assert result.status == 'done' and result.verification.status == 'failed'
    assert session.messages == result.messages and session.state.exists()


def test_receipt_does_not_verify_a_different_workspace(workflow):
    receipt = workflow.verified_export('proof.json')['completion']
    moved = workflow.workspace.parent / 'different'
    moved.mkdir()
    (moved / 'proof.json').write_bytes((workflow.workspace / 'proof.json').read_bytes())
    other = Workflow(workflow.database, moved)
    checked = other.recheck_verification(receipt['id'])
    assert checked['historical'] == receipt and checked['current']['status'] == 'failed'


def test_time_advance_checks_original_snapshot_without_new_ranking(workflow, monkeypatch):
    import atrm.jobs.verification as verification
    import atrm.jobs.workflow as module

    receipt = workflow.verified_export('proof.json')['completion']
    monkeypatch.setattr(verification, 'observed_time', lambda: '2099-01-01T00:00:00+00:00')

    def forbidden(*args, **kwargs):
        raise AssertionError('Historical report must not be regenerated')

    monkeypatch.setattr(module, 'shortlist', forbidden)
    checked = workflow.recheck_verification(receipt['id'])
    assert checked['historical'] == receipt and checked['current']['status'] == 'verified'
    assert checked['current']['evidence']['observed_at'] == '2099-01-01T00:00:00+00:00'
    assert checked['historical']['as_of'] != checked['current']['evidence']['observed_at']
    assert 'Original report and as-of time only' in checked['scope']


def test_export_observes_contrary_bytes_before_persisting(workflow, monkeypatch):
    save = workflow._save

    def tamper(path, report):
        result = save(path, report)
        path.write_text('{}')
        return result

    monkeypatch.setattr(workflow, '_save', tamper)
    receipt = workflow.verified_export('proof.json', 2)['completion']
    assert receipt['verification']['status'] == 'failed'
    assert receipt['verification']['evidence']['sha256'] != receipt['artifact']['sha256']
    assert workflow.recheck_verification(receipt['id'])['historical'] == receipt


def test_writer_cannot_redefine_captured_report(workflow, monkeypatch):
    save = workflow._save

    def replace_report(path, report):
        report['jobs'] = []
        return save(path, report)

    monkeypatch.setattr(workflow, '_save', replace_report)
    receipt = workflow.verified_export('proof.json', 2)['completion']
    assert len(receipt['report']['jobs']) == 2
    assert receipt['verification']['status'] == 'failed'


def test_cli_recheck_of_unknown_receipt_or_tampered_artifact_is_not_success(workflow, capsys):
    code, shown, errors = invoke(workflow, capsys, 'verification', 'missing-receipt')
    assert code != 0 and shown is None and 'Unknown verification receipt' in errors
    receipt = workflow.verified_export('proof.json', 2)['completion']
    (workflow.workspace / 'proof.json').write_text('{}')
    code, checked, _ = invoke(workflow, capsys, 'verification', receipt['id'])
    assert code == 1 and checked['current']['status'] == 'failed'
    assert checked['historical']['verification']['status'] == 'verified'
