import hashlib

import pytest
from test_google_actions import approve, event, setup, writes

from atrm.google import GoogleError
from atrm.google_actions import ActionStore, google_write_tools
from atrm.tools import Registry


def strict(tmp_path):
    _, google, fake = setup(tmp_path)
    registry = Registry(approve)
    path = tmp_path / '.atrm' / 'google-actions.sqlite'
    workspace = tmp_path / 'workspace'
    google_write_tools(registry, google, path, ['calendar', 'drive'],
                       require_grants=True, workspace=workspace)
    return registry, google, fake, ActionStore(path, workspace=workspace, require_grants=True)


async def prepare(registry, payload=None):
    payload = payload or event()
    return await registry.execute('google_action_prepare', {
        'operation': 'calendar_create', 'action_id': payload['action_id'],
        'arguments': {k: v for k, v in payload.items() if k != 'action_id'}})


async def test_exact_approval_and_changed_payload(tmp_path):
    registry, google, fake, store = strict(tmp_path)
    try:
        grant = await prepare(registry)
        assert grant['decision'] == 'requested' and grant['version'] == 1 and writes(fake) == []
        denied = await registry.execute('calendar_create', event())
        assert 'approval' in denied['error'] and writes(fake) == []
        approved = store.decide_grant('review-event', 1, True)
        assert approved['version'] == 2
        with pytest.raises(GoogleError, match='Stale'):
            store.decide_grant('review-event', 1, True)
        changed = await registry.execute('calendar_create', event(title='Changed effect'))
        assert 'different arguments' in changed['error'] and writes(fake) == []
        result = await registry.execute('calendar_create', event())
        assert result['state'] == 'succeeded' and len(writes(fake)) == 1
        assert store.grant_status('review-event')['admissions'][0]['grant_version'] == 2
        again = await registry.execute('calendar_create', event())
        assert again['state'] == 'succeeded' and len(writes(fake)) == 1
    finally:
        await google.http.aclose()


async def test_revoke_prevents_admission_but_not_read_only_reconciliation(tmp_path):
    registry, google, fake, store = strict(tmp_path)
    try:
        await prepare(registry)
        store.decide_grant('review-event', 1, True)
        store.decide_grant('review-event', 2, False)
        denied = await registry.execute('calendar_create', event())
        assert 'approval' in denied['error'] and writes(fake) == []
        store.decide_grant('review-event', 3, True)
        fake.lose_response = True
        result = await registry.execute('calendar_create', event())
        assert result['state'] == 'unknown' and len(writes(fake)) == 1
        store.decide_grant('review-event', 4, False)
        result = await registry.execute('google_action_reconcile', {'action_id': 'review-event'})
        assert result['state'] == 'succeeded' and len(writes(fake)) == 1
        grant = store.grant_status('review-event')
        assert grant['decision'] == 'revoked' and grant['admissions'][0]['grant_version'] == 4
        with pytest.raises(GoogleError, match='unadmitted'):
            store.decide_grant('review-event', 5, True)
    finally:
        await google.http.aclose()


async def test_binding_covers_scope_account_and_unknown_legacy_actions(tmp_path):
    registry, google, _, store = strict(tmp_path)
    try:
        await prepare(registry)
        foreign = ActionStore(store.path, workspace=tmp_path / 'different', require_grants=True)
        assert not foreign.grant_status('review-event')['matches_current_scope']
        with pytest.raises(GoogleError, match='workspace'):
            foreign.decide_grant('review-event', 1, True)
        store.decide_grant('review-event', 1, True)
        with pytest.raises(GoogleError, match='approval'):
            foreign.claim('review-event')
        with pytest.raises(GoogleError, match='sign-in'):
            store.reserve('review-event', 'calendar_create', 'different-account', event())
        old = ActionStore(tmp_path / 'legacy.sqlite')
        old.reserve('old', 'calendar_create', hashlib.sha256(b'account').hexdigest(), event(), 'resource')
        action, admitted = old.claim('old')
        assert admitted
        old.finish(action, 'unknown')
        with pytest.raises(GoogleError, match='uncertain'):
            old.prepare_grant('old')
    finally:
        await google.http.aclose()


async def test_revocation_after_admission_preserves_prior_effect_authority(tmp_path):
    registry, google, fake, store = strict(tmp_path)
    try:
        await prepare(registry)
        store.decide_grant('review-event', 1, True)
        original = google.request

        async def revoke_then_send(*args, **kwargs):
            assert store.grant_status('review-event')['admissions']
            store.decide_grant('review-event', 2, False)
            return await original(*args, **kwargs)

        google.request = revoke_then_send
        result = await registry.execute('calendar_create', event())
        assert result['state'] == 'succeeded' and len(writes(fake)) == 1
        assert store.grant_status('review-event')['decision'] == 'revoked'
    finally:
        await google.http.aclose()


def test_expired_claim_is_uncertain_not_a_second_admission(tmp_path):
    now = [0]
    store = ActionStore(tmp_path / 'a.sqlite', clock=lambda: now[0], require_grants=True)
    store.reserve('id', 'calendar_update', 'account', {'event_id': 'e', 'etag': 'v1'})
    store.prepare_grant('id')
    store.decide_grant('id', 1, True)
    action, claimed = store.claim('id')
    assert claimed
    now[0] = 121
    assert store.reconciliation_action('id')['state'] == 'unknown'
    assert store.claim('id')[1] is False
    assert len(store.grant_status('id')['admissions']) == 1
    store.finish(action, 'succeeded', {'late': True})
    assert store.status('id')['state'] == 'unknown'  # late worker cannot overwrite reconciliation state


async def test_prepare_cannot_approve_itself_and_cli_decisions_need_exact_version(tmp_path, capsys):

    registry, google, fake, store = strict(tmp_path)
    try:
        args = event()
        result = await registry.execute('google_action_prepare', {
            'operation': 'calendar_create', 'action_id': args['action_id'],
            'arguments': {**{k: v for k, v in args.items() if k != 'action_id'}, 'approve': True}})
        assert 'error' in result and writes(fake) == []
        await prepare(registry)
        assert store.grant_status('review-event')['decision'] == 'requested'
    finally:
        await google.http.aclose()


def test_cli_approval_and_revocation_require_current_version(tmp_path, capsys):
    from atrm.cli import main

    store = ActionStore(tmp_path / '.atrm' / 'google-actions.sqlite', workspace=tmp_path / 'workspace')
    store.reserve('review-event', 'calendar_create', 'account', event())
    store.prepare_grant('review-event')
    config = tmp_path / 'atrm.toml'
    config.write_text('model="fake"\nworkspace="workspace"\n')
    with pytest.raises(SystemExit) as approved:
        main(['--config', str(config), 'grants', 'approve', 'review-event', '--version', '1'])
    assert approved.value.code == 0
    assert store.grant_status('review-event')['decision'] == 'approved'
    with pytest.raises(SystemExit) as stale:
        main(['--config', str(config), 'grants', 'revoke', 'review-event', '--version', '1'])
    assert stale.value.code == 1
    assert store.grant_status('review-event')['decision'] == 'approved'
    with pytest.raises(SystemExit) as revoked:
        main(['--config', str(config), 'grants', 'revoke', 'review-event', '--version', '2'])
    assert revoked.value.code == 0
    assert store.grant_status('review-event')['decision'] == 'revoked'
    capsys.readouterr()
