"""Mocked source and crash-boundary tests: no account, browser, source or model calls."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx2
import pytest
from test_google import message

from atrm import cli
from atrm.jobs.collection import Collector, plan, run_lock
from atrm.jobs.contracts import digest
from atrm.jobs.matching import shortlist
from atrm.jobs.source_runtime import collect, himalayas_get
from atrm.jobs.sources import HIMALAYAS_SEARCH, GmailAlerts, Himalayas, SourceFailure
from atrm.jobs.store import Store
from atrm.jobs.workflow import Workflow

NOW = '2026-12-07T10:00:00+00:00'


def job(identifier='one', **extra):
    return {'guid': f'https://himalayas.app/companies/example/jobs/{identifier}', 'title': 'Senior Python Engineer',
            'companyName': 'Example', 'companySlug': 'example', 'description': '<p>Build Python search systems.</p>',
            'seniority': ['Senior'], 'locationRestrictions': [{'alpha2': 'IN', 'name': 'India', 'slug': 'india'}],
            'timezoneRestrictions': [], 'expiryDate': 1900000000, 'currency': 'USD', 'salaryPeriod': 'annual',
            'minSalary': 100000, 'maxSalary': 150000, 'applicationLink': 'https://careers.example/apply?tracking=keep', **extra}


def specification(*sources, **limits):
    return {'version': 1, 'sources': list(sources),
            'limits': {'requests': 20, 'pages': 6, 'records': 10, 'wait_seconds': 120, 'request_timeout': 10, **limits}}


H = {'id': 'himalayas', 'adapter': 'himalayas', 'query': {'keyword': 'Python', 'country': 'India'}}
G = {'id': 'alerts', 'adapter': 'gmail', 'query': {'label_ids': ['JOB_ALERTS']}}


def adapter_h(get):
    return Himalayas(get, H['query'])


def adapter_g(get, **extra):
    return GmailAlerts(get, labels=['JOB_ALERTS'], scope='label:JobAlerts -in:trash', account_binding='synthetic-account', **extra)


def mail(identifier='m1', body='https://www.linkedin.com/jobs/view/123/', html=False):
    raw = message(identifier, 'Authored job alert', body, html_only=html)
    raw['labelIds'] = ['JOB_ALERTS']
    return raw


def career(store):
    store.set_profile({'target_titles': ['Python Engineer'], 'required': {'countries': ['India']},
                       'evidence': [{'id': 'python', 'text': 'Built Python systems.', 'terms': ['Python']}]})


async def test_collection_paginates_past_short_pages_and_preserves_source_evidence(tmp_path):
    hget = AsyncMock(side_effect=[{'jobs': [job()], 'totalCount': 1}, {'jobs': [job('two')]}, {'jobs': []}])
    gget = AsyncMock(side_effect=[{'messages': [{'id': 'm1'}], 'nextPageToken': 'page-2'}, mail(),
                                 {'messages': [{'id': 'm2'}]}, mail('m2', '<a href="https://www.linkedin.com/jobs/view/123/?x=1">Job</a>', html=True)])
    path = tmp_path / 'jobs.sqlite'
    with Store(path) as store:
        career(store)
    run = await Collector(path, now=lambda: NOW).collect(specification(H, G),
                {'himalayas': adapter_h(hget), 'alerts': adapter_g(gget)}, 'first')
    assert run['status'] == 'finished' and run['requests'] == 7 and run['pages'] == 5
    assert run['records'] == 4  # observations, not unique vacancies
    assert [c.kwargs['params']['page'] for c in hget.await_args_list] == [1, 2, 3]
    assert gget.await_args_list[0].kwargs['params']['labelIds'] == ['JOB_ALERTS']
    assert gget.await_args_list[0].kwargs['params']['q'] == 'label:JobAlerts -in:trash'
    assert gget.await_args_list[2].kwargs['params']['pageToken'] == 'page-2'
    assert all('/threads' not in c.args[0] and '/attachments' not in c.args[0] for c in gget.await_args_list)
    with Store(path) as store:
        report = shortlist(store)
        assert len(report['jobs']) == 3
        assert report['discovery_status'] == 'imported_snapshots_only'
        hjob = next(j for j in report['jobs'] if j['companies'] == ['Example'])
        assert hjob['sources'][0]['attribution'] == {'name': 'Himalayas', 'url': 'https://himalayas.app'}
        assert hjob['sources'][0]['application_url'] == 'https://careers.example/apply?tracking=keep'
        rows = store.db.execute('SELECT * FROM collection_receipts').fetchall()
        assert len(rows) == 7
        for row in rows:
            assert digest(json.loads(row['raw'])) == row['raw_sha256']
            assert store.db.execute('SELECT 1 FROM snapshots WHERE id=?', (row['snapshot_id'],)).fetchone()
        assert store.db.execute("SELECT count(*) FROM collection_admissions WHERE outcome='received'").fetchone()[0] == 7
    # Reopening a finished run never asks its providers again.
    before = hget.await_count + gget.await_count
    await Collector(path, now=lambda: NOW).collect(specification(H, G),
                {'himalayas': adapter_h(hget), 'alerts': adapter_g(gget)}, 'first', resume=True)
    assert hget.await_count + gget.await_count == before


async def test_limits_apply_to_requests_pages_and_records_without_successful_empty_claims(tmp_path):
    for index, limits in enumerate(({'requests': 1}, {'pages': 1}, {'records': 1})):
        get = AsyncMock(return_value={'jobs': [job(), job('two')]})
        path = tmp_path / f'{index}.sqlite'
        run = await Collector(path, now=lambda: NOW).collect(specification(H, **limits), {'himalayas': adapter_h(get)}, 'bounded')
        assert run['status'] == 'limited' and run['requests'] == 1 and get.await_count == 1
        assert run['records'] <= run['plan']['limits']['records']
        with Store(path) as store:
            assert store.sources()[-1]['status'] == 'partial'
        await Collector(path, now=lambda: NOW).collect(specification(H, **limits), {'himalayas': adapter_h(get)}, 'bounded', resume=True)
        assert get.await_count == 1


async def test_interrupted_read_stays_charged_and_resume_cannot_change_scope_or_limits(tmp_path):
    get = AsyncMock(side_effect=KeyboardInterrupt())
    path = tmp_path / 'jobs.sqlite'
    coordinator = Collector(path, now=lambda: NOW)
    spec = specification(H, requests=2)
    with pytest.raises(KeyboardInterrupt):
        await coordinator.collect(spec, {'himalayas': adapter_h(get)}, 'resume')
    with Store(path) as store:
        saved = json.loads(store.db.execute('SELECT payload FROM collection_runs').fetchone()[0])
        assert saved['requests'] == 1 and saved['wait_seconds'] == 10 and saved['inflight']
        assert store.vacancies() == []
    for changed in (specification(H, requests=3), specification({**H, 'query': {'keyword': 'Private resume'}})):
        with pytest.raises(ValueError, match='changed|does not match'):
            await coordinator.collect(changed, {'himalayas': adapter_h(get)}, 'resume', resume=True)
    with pytest.raises(ValueError, match='--resume'):
        await coordinator.collect(spec, {'himalayas': adapter_h(get)}, 'resume')
    get.side_effect = None
    get.return_value = {'jobs': []}
    final = await coordinator.collect(spec, {'himalayas': adapter_h(get)}, 'resume', resume=True)
    assert final['requests'] == 2 and final['wait_seconds'] >= 10
    with Store(path) as store:
        outcomes = [r[0] for r in store.db.execute('SELECT outcome FROM collection_admissions ORDER BY sequence')]
        assert outcomes == ['response_unknown', 'received']


async def test_commit_failure_rolls_back_observations_and_checkpoint_together(tmp_path, monkeypatch):
    path = tmp_path / 'jobs.sqlite'
    get = AsyncMock(return_value={'jobs': [job()]})
    original = Store._ingest

    def broken(store, value, checked):
        original(store, value, checked)
        raise RuntimeError('Simulated interruption before checkpoint commit')

    monkeypatch.setattr(Store, '_ingest', broken)
    with pytest.raises(RuntimeError):
        await Collector(path, now=lambda: NOW).collect(specification(H), {'himalayas': adapter_h(get)}, 'atomic')
    with Store(path) as store:
        assert store.vacancies() == [] and store.sources() == []
        assert store.db.execute('SELECT count(*) FROM collection_receipts').fetchone()[0] == 0
        assert json.loads(store.db.execute('SELECT payload FROM collection_runs').fetchone()[0])['requests'] == 1


async def test_rate_limit_is_recorded_without_retry_and_other_sources_continue(tmp_path):
    hget = AsyncMock(side_effect=SourceFailure('throttled', 'rate_limited', 60))
    gget = AsyncMock(return_value={'resultSizeEstimate': 0})
    path = tmp_path / 'jobs.sqlite'
    run = await Collector(path, now=lambda: NOW).collect(specification(H, G),
                {'himalayas': adapter_h(hget), 'alerts': adapter_g(gget)}, 'throttle')
    assert run['sources']['himalayas']['status'] == 'throttled'
    assert run['sources']['alerts']['status'] == 'ok'
    assert hget.await_count == 1
    with Store(path) as store:
        source = next(s for s in store.sources() if s['source'] == 'himalayas')
        assert source['provider_meta']['collection']['error']['retry_after'] == 60


async def test_gmail_never_reads_unlisted_ids_and_missing_messages_do_not_drop_the_rest(tmp_path):
    get = AsyncMock(side_effect=[{'messages': [{'id': 'gone'}, {'id': 'm2'}]},
                                SourceFailure('failed', 'not_found'), mail('m2')])
    run = await Collector(tmp_path / 'jobs.sqlite', now=lambda: NOW).collect(specification(G), {'alerts': adapter_g(get)}, 'mail')
    assert run['records'] == 1 and run['sources']['alerts']['status'] == 'partial'
    assert run['sources']['alerts']['warnings'] == ['listed_message_missing']
    assert [c.args[0].rsplit('/', 1)[1] for c in get.await_args_list] == ['messages', 'gone', 'm2']


async def test_changed_gmail_account_is_not_a_resume_of_the_old_run(tmp_path):
    get = AsyncMock(side_effect=KeyboardInterrupt())
    path = tmp_path / 'jobs.sqlite'
    with pytest.raises(KeyboardInterrupt):
        await Collector(path).collect(specification(G), {'alerts': adapter_g(get)}, 'account')
    changed = GmailAlerts(get, labels=['JOB_ALERTS'], scope='label:JobAlerts -in:trash', account_binding='other-account')
    with pytest.raises(ValueError, match='changed'):
        await Collector(path).collect(specification(G), {'alerts': changed}, 'account', resume=True)


def test_run_lock_refuses_a_second_collector_without_assuming_worker_death(tmp_path):
    with run_lock(tmp_path / 'jobs.sqlite', 'same'):  # noqa: SIM117 - lock must precede the exception check
        with pytest.raises(ValueError, match='already active'), run_lock(tmp_path / 'jobs.sqlite', 'same'):
            pass


def test_source_normalization_keeps_unknowns_attribution_and_opaque_ids():
    source = adapter_h(None)
    raw = job('one', guid='opaque-one', timezoneRestrictions=['+05:30'], seniority=['Mid-level', 'Senior'])
    result = source.consume({}, source.operation({}), {'jobs': [raw]}, NOW)
    normalized = result['jobs'][0]
    assert 'countries' not in normalized and 'seniority' not in normalized
    assert normalized['application_url'] == raw['applicationLink']
    assert normalized['provider_job_id'] == 'opaque-one'
    assert 'timezone_eligibility_not_evaluated' in result['warnings']
    assert normalized['salary_period'] == 'year'
    assert 'Build Python' in normalized['description'] and '<p>' not in normalized['description']


async def test_malformed_and_repeated_responses_are_not_successful_empty_searches(tmp_path):
    for index, responses in enumerate(([{'not_jobs': []}], [{'jobs': [job()]}, {'jobs': [job()]}])):
        get = AsyncMock(side_effect=responses)
        path = tmp_path / f'{index}.sqlite'
        run = await Collector(path, now=lambda: NOW).collect(specification(H), {'himalayas': adapter_h(get)}, 'bad')
        assert run['sources']['himalayas']['status'] in ('failed', 'partial')
        assert run['sources']['himalayas']['warnings']


async def test_http_transport_uses_fixed_endpoint_no_redirects_and_mocked_data():
    requests = []

    def transport(request):
        requests.append(request)
        return httpx2.Response(429, headers={'Retry-After': '45'}, json={'error': 'mocked'})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(transport)) as http:
        with pytest.raises(SourceFailure) as error:
            await himalayas_get(http, HIMALAYAS_SEARCH, {'q': 'Python'})
        assert error.value.status == 'throttled' and error.value.retry_after == 45
        with pytest.raises(ValueError, match='Unexpected'):
            await himalayas_get(http, 'https://evil.example', {})
    assert len(requests) == 1 and requests[0].method == 'GET'


async def test_cli_default_only_reviews_plan_without_constructing_source_clients(tmp_path, monkeypatch, capsys):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    (workspace / 'collect.json').write_text(json.dumps(specification(H, G)))

    def forbidden(*args, **kwargs):
        raise AssertionError('No source/model/client/keychain access in plan-only mode')

    monkeypatch.setattr(cli, 'google_client', forbidden)
    monkeypatch.setattr(cli, 'model_client', forbidden)
    monkeypatch.setattr(httpx2, 'AsyncClient', forbidden)
    # Use the synchronous CLI in a worker, since the test already has an event loop.
    import asyncio

    def command():
        with pytest.raises(SystemExit) as exit_info:
            cli.main(['--config', str(tmp_path / 'atrm.toml'), 'jobs', 'collect', '--plan', 'collect.json', '--run', 'review'])
        assert exit_info.value.code == 0

    await asyncio.to_thread(command)
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'plan_only'
    assert not (tmp_path / '.atrm/jobs.sqlite').exists()


async def test_existing_google_access_wiring_is_mocked_and_never_signs_in(tmp_path, monkeypatch):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    (workspace / 'collect.json').write_text(json.dumps(specification(G)))
    google = SimpleNamespace(client_id='synthetic-client',
        saved=Mock(return_value={'refresh_token': 'synthetic-secret', 'scope': 'gmail-readonly'}),
        services=Mock(return_value=['gmail']), get=AsyncMock(return_value={'resultSizeEstimate': 0}),
        http=SimpleNamespace(aclose=AsyncMock()), login=AsyncMock())
    monkeypatch.setattr(cli, 'google_client', lambda *a: google)
    args = SimpleNamespace(plan='collect.json', live=True, run='mock-activation', resume=False)
    result = await collect(args, {'google': {'gmail_query': 'label:JobAlerts'}}, tmp_path,
                           Workflow(tmp_path / '.atrm/jobs.sqlite', workspace))
    assert result['sources']['alerts']['status'] == 'ok'
    google.login.assert_not_awaited()
    google.http.aclose.assert_awaited_once()
    assert 'synthetic-secret' not in json.dumps(result)
    assert google.get.await_args.kwargs['params']['q'] == 'label:JobAlerts'


@pytest.mark.parametrize('bad', [
    {'requests': 0}, {'requests': True}, {'pages': 21}, {'records': 501}, {'wait_seconds': float('nan')}, {'request_timeout': 61}
])
def test_invalid_limits_fail_before_collection(bad):
    with pytest.raises(ValueError):
        plan(specification(H, **bad))


async def test_crash_after_commit_resumes_from_committed_cursor_not_stale_memory(tmp_path):
    path = tmp_path / 'jobs.sqlite'
    get = AsyncMock(side_effect=[{'jobs': [job()]}, {'jobs': []}])

    def crash():
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        await Collector(path, now=lambda: NOW, after_checkpoint=crash).collect(
            specification(H), {'himalayas': adapter_h(get)}, 'after-commit')
    with Store(path) as store:
        saved = json.loads(store.db.execute('SELECT payload FROM collection_runs').fetchone()[0])
        assert saved['inflight'] is None and saved['records'] == 1
        assert saved['sources']['himalayas']['cursor']['page'] == 2
        assert store.db.execute('SELECT count(*) FROM collection_receipts').fetchone()[0] == 1
    final = await Collector(path, now=lambda: NOW).collect(specification(H), {'himalayas': adapter_h(get)},
                                                         'after-commit', resume=True)
    assert final['requests'] == 2 and final['records'] == 1
    assert get.await_args_list[-1].kwargs['params']['page'] == 2


async def test_gmail_resume_finishes_pending_details_without_relisting(tmp_path):
    get = AsyncMock(side_effect=[{'messages': [{'id': 'm1'}, {'id': 'm2'}]}, KeyboardInterrupt(), mail('m1'), mail('m2')])
    path = tmp_path / 'jobs.sqlite'
    with pytest.raises(KeyboardInterrupt):
        await Collector(path, now=lambda: NOW).collect(specification(G, requests=4), {'alerts': adapter_g(get)}, 'pending')
    run = await Collector(path, now=lambda: NOW).collect(specification(G, requests=4), {'alerts': adapter_g(get)}, 'pending', resume=True)
    assert run['requests'] == 4 and run['pages'] == 1 and run['status'] == 'finished'
    assert [c.args[0].rsplit('/', 1)[1] for c in get.await_args_list] == ['messages', 'm1', 'm1', 'm2']


async def test_interruption_cannot_refill_wait_allowance(tmp_path):
    get = AsyncMock(side_effect=KeyboardInterrupt())
    path = tmp_path / 'jobs.sqlite'
    spec = specification(H, wait_seconds=5, request_timeout=5)
    with pytest.raises(KeyboardInterrupt):
        await Collector(path).collect(spec, {'himalayas': adapter_h(get)}, 'time-cap')
    final = await Collector(path).collect(spec, {'himalayas': adapter_h(get)}, 'time-cap', resume=True)
    assert final['status'] == 'limited' and final['wait_seconds'] == 5 and get.await_count == 1


async def test_dropped_filters_and_provider_warnings_survive_final_empty_page(tmp_path):
    get = AsyncMock(side_effect=[{'jobs': [job()], 'filters_dropped': ['country'], 'warnings': ['Provider note']}, {'jobs': []}])
    path = tmp_path / 'jobs.sqlite'
    run = await Collector(path, now=lambda: NOW).collect(specification(H), {'himalayas': adapter_h(get)}, 'warnings')
    assert run['sources']['himalayas']['status'] == 'partial'
    with Store(path) as store:
        assert store.sources()[-1]['filters_dropped'] == ['country']
        assert store.sources()[-1]['warnings'] == ['provider_warnings_present']


async def test_known_expired_himalayas_jobs_do_not_remain_in_active_shortlist(tmp_path):
    from datetime import datetime

    get = AsyncMock(side_effect=[{'jobs': [job(expiryDate=1)]}, {'jobs': []}])
    path = tmp_path / 'jobs.sqlite'
    with Store(path) as store:
        career(store)
    await Collector(path, now=lambda: NOW).collect(specification(H), {'himalayas': adapter_h(get)}, 'expired-job')
    with Store(path) as store:
        report = shortlist(store, now=datetime.fromisoformat(NOW))
        assert report['jobs'] == [] and report['expired_jobs'] == 1
        assert len(store.vacancies()) == 1  # private historical evidence, not an active listing


async def test_changed_message_identity_and_error_payloads_are_failures(tmp_path):
    for index, (adapter, spec) in enumerate((
        (adapter_g(AsyncMock(side_effect=[{'messages': [{'id': 'm1'}]}, mail('other') ])), specification(G)),
        (adapter_h(AsyncMock(return_value={'jobs': [], 'error': 'Failure, not empty results'})), specification(H))
    )):
        name = spec['sources'][0]['id']
        path = tmp_path / f'{index}.sqlite'
        run = await Collector(path, now=lambda: NOW).collect(spec, {name: adapter}, 'failure')
        assert run['records'] == 0 and run['sources'][name]['status'] == 'failed'


def test_collection_status_does_not_initialize_or_widen_source_access(tmp_path):
    from atrm.jobs.collection import collection_status

    path = tmp_path / 'absent.sqlite'
    with pytest.raises(ValueError, match='Unknown'):
        collection_status(path, 'missing')
    assert not path.exists()


def test_invalid_gmail_scope_cannot_silently_broaden_access():
    with pytest.raises(ValueError, match='scope'):
        GmailAlerts(None, labels=['JOB_ALERTS'], scope=False, account_binding='fixture')


async def test_redirects_are_not_followed_by_himalayas_transport():
    requests = []

    def transport(request):
        requests.append(request)
        return httpx2.Response(302, headers={'Location': 'https://evil.example/collect'})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(transport)) as http:
        with pytest.raises(SourceFailure) as error:
            await himalayas_get(http, HIMALAYAS_SEARCH, {'q': 'Python'})
        assert error.value.http_status == 302
    assert len(requests) == 1 and requests[0].url.host == 'himalayas.app'


async def test_changed_adapter_artifact_cannot_reuse_a_finished_run(tmp_path):
    path = tmp_path / 'jobs.sqlite'
    get = AsyncMock(return_value={'jobs': []})
    await Collector(path, now=lambda: NOW).collect(specification(H), {'himalayas': adapter_h(get)}, 'versioned')
    changed = adapter_h(get)
    changed.binding['code_artifact'] = 'different-reviewed-implementation'
    with pytest.raises(ValueError, match='changed'):
        await Collector(path, now=lambda: NOW).collect(specification(H), {'himalayas': changed}, 'versioned', resume=True)
    assert get.await_count == 1


async def test_untrusted_listing_ids_cannot_redirect_gmail_message_reads(tmp_path):
    get = AsyncMock(return_value={'messages': [{'id': '../threads/other'}]})
    run = await Collector(tmp_path / 'jobs.sqlite', now=lambda: NOW).collect(
        specification(G), {'alerts': adapter_g(get)}, 'bad-message-id')
    assert get.await_count == 1
    assert run['sources']['alerts']['status'] == 'failed'
    assert run['sources']['alerts']['warnings'] == ['invalid_message_id']
