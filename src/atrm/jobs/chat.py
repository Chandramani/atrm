"""Host-owned chat proposals over the shared collector and job store."""
import json
import uuid
from types import SimpleNamespace

from .collection import collection_status, plan
from .contracts import digest
from .source_runtime import collect_plan
from .store import Store


def career_profile(value):
    """Stable internal evidence identities; callers supply experience, never IDs."""
    if not isinstance(value, dict):
        raise ValueError('Career profile must be an object')
    result = dict(value)
    evidence = value.get('evidence', [])
    if not isinstance(evidence, list):
        raise ValueError('Career evidence must be a list')
    rows = []
    for row in evidence:
        if not isinstance(row, dict) or set(row) - {'text', 'terms'}:
            raise ValueError('Evidence accepts text and matching terms only; IDs are internal')
        rows.append({**row, 'id': 'experience-' + digest(row)[:24]})
    result['evidence'] = rows
    return result


class ChatSearch:
    def __init__(self, workflow, config, base):
        self.workflow, self.config, self.base = workflow, config, base

    def prepare(self, value):
        specification = plan(value)
        # Conservative chat ceiling, independent of model-proposed values.
        limits = specification['limits']
        if limits['requests'] > 20 or limits['pages'] > 4 or limits['records'] > 50 or limits['wait_seconds'] > 90 or limits['request_timeout'] > 15:
            raise ValueError('Chat collection caps: 20 requests, 4 pages, 50 observations, 90 seconds, 15 seconds/request')
        identifier = 'search-' + uuid.uuid4().hex
        with Store(self.workflow.database) as store, store.db:
            store.db.execute('CREATE TABLE IF NOT EXISTS chat_search_plans (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            store.db.execute('INSERT INTO chat_search_plans VALUES (?, ?)', (identifier, json.dumps(specification)))
        return {'search_id': identifier, 'plan': specification, 'status': 'awaiting_collection_approval',
                'effects': 'Local plan saved only; no sources contacted. Collection requires separate approval.'}

    async def collect(self, identifier, specification, resume=False):
        with Store(self.workflow.database) as store:
            exists = store.db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_search_plans'").fetchone()
            row = store.db.execute('SELECT payload FROM chat_search_plans WHERE id=?', (identifier,)).fetchone() if exists else None
        if row is None or json.loads(row['payload']) != specification:
            raise ValueError('Collection must match the exact saved plan; prepare and approve a new plan for changes')
        return await collect_plan(specification, SimpleNamespace(run=identifier, live=True, resume=resume),
                                  self.config, self.base, self.workflow)

    def status(self, identifier):
        return collection_status(self.workflow.database, identifier)

    def searches(self):
        with Store(self.workflow.database) as store:
            exists = store.db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_search_plans'").fetchone()
            rows = store.db.execute('SELECT id, payload FROM chat_search_plans ORDER BY rowid DESC LIMIT 20').fetchall() if exists else []
        result = []
        for row in rows:
            try:
                state = self.status(row['id'])['status']
            except ValueError:
                state = 'prepared_not_collected'
            result.append({'search_id': row['id'], 'plan': json.loads(row['payload']), 'status': state})
        return {'searches': result}

    def save_profile(self, value):
        with Store(self.workflow.database) as store:
            return store.set_profile(career_profile(value))
