import json
import subprocess
import sys

from atrm import cli
from atrm.runtime_contracts import STATUSES, cases_identity, run_contracts, specification


def test_optimized_interpreter_cannot_publish_false_passes():
    result = subprocess.run([sys.executable, '-O', '-c',
                             'import asyncio,json; from atrm.runtime_contracts import run_contracts; '
                             'print(json.dumps(asyncio.run(run_contracts(2))))'],
                            capture_output=True, text=True, check=True)
    report = json.loads(result.stdout)
    assert report['counts']['invalid'] == 9 and report['counts']['pass'] == 0


async def test_versioned_contracts_execute_the_actual_runtime_offline():
    report = await run_contracts(2)
    assert report['protocol'] == 'runtime-contracts-v1'
    assert [c['id'] for c in report['cases']] == [c['id'] for c in specification()['cases']]
    assert report['counts']['pass'] == 9
    assert set(report['counts']) == set(STATUSES)
    assert report['case_hash'] == cases_identity()
    assert report['accounting']['live_provider_calls'] == 0
    assert report['accounting']['billed_cost_usd'] is None
    evidence = {r['id']: r['evidence'] for r in report['cases']}
    assert evidence['recovery']['outcome'] == 'unknown'
    assert evidence['completion']['acceptance'] == 'failed'
    assert evidence['grants']['writes'] == 1
    assert evidence['child']['reuse'] == 'fresh receipt, no requests'
    assert evidence['unsupported']['remote_freshness'] == 'unsupported'


async def test_failed_and_invalid_profiles_are_not_silently_scored_pass():
    report = await run_contracts(1)
    assert report['counts']['fail'] == 1
    assert next(c for c in report['cases'] if c['id'] == 'step_profile')['status'] == 'fail'
    invalid = await run_contracts(0)
    assert invalid['counts']['invalid'] == 9 and invalid['counts']['pass'] == 0


def test_offline_cli_needs_no_config_or_credentials(tmp_path, monkeypatch, capsys):
    import pytest

    monkeypatch.chdir(tmp_path)
    for name in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GEMINI_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    output = tmp_path / 'report.json'
    with pytest.raises(SystemExit) as done:
        cli.main(['ops', 'eval', '--max-steps', '2', '--output', str(output)])
    assert done.value.code == 0
    report = json.loads(output.read_text())
    assert report['counts']['pass'] == 9 and output.stat().st_mode & 0o777 == 0o600
    before = output.read_bytes()
    with pytest.raises(SystemExit) as refused:
        cli.main(['ops', 'eval', '--output', str(output)])
    assert refused.value.code == 1 and output.read_bytes() == before
    capsys.readouterr()
