"""Constrained chat tools over the shared job workflow and approval boundary."""

from ..tools import Tool, object_schema
from .contracts import STAGES


def job_tools(registry, workflow, config=None, base=None):
    workflow.taint = registry.taint
    definitions = (
        ("jobs_profile", "Read the user's explicitly saved career evidence and constraints", {}, [],
         lambda a: workflow.profile(), False, False),
        ("jobs_import_snapshot", "Import a saved source snapshot from a workspace JSON file into the local job pipeline",
         {"path": {"type": "string"}}, ["path"], lambda a: workflow.import_snapshot(a["path"]), True, True),
        ("jobs_shortlist", "Assess imported vacancies using literal career evidence and declared constraints; report unknowns, conflicts and incomplete sources",
         {}, [], lambda a: workflow.shortlist(), False, True),
        ("jobs_pipeline", "Read local pipeline stages and the source-status history; a tracked applied stage is a user record, not proof of submission",
         {}, [], lambda a: workflow.pipeline(), False, True),
        ("jobs_mark", "Update a local pipeline stage with the user's reason; does not apply, message or change an external account",
         {"job_id": {"type": "string"}, "stage": {"type": "string", "enum": list(STAGES)},
          "reason": {"type": "string", "minLength": 1}}, ["job_id", "stage", "reason"],
         lambda a: workflow.mark(a["job_id"], a["stage"], a["reason"]), True, True),
    )
    for name, description, properties, required, action, writes, outside in definitions:
        async def handler(arguments, action=action):
            return action(arguments)

        registry.add(Tool(name, description, object_schema(properties, required), handler,
                          requires_approval=writes, untrusted=outside, private=True, quarantine=outside))

    if config is None or base is None:
        return  # Compatibility for offline/local-only callers.
    from .chat import ChatSearch

    search = ChatSearch(workflow, config, base)
    plan_schema = {"type": "object"}
    def progress(result):
        return {key: result[key] for key in ('id', 'status', 'requests', 'pages', 'records')} | {
            'sources': {name: {key: item.get(key) for key in ('status', 'done', 'records', 'warnings')}
                        for name, item in result['sources'].items()},
            'limits': result['plan']['limits'], 'effects': 'Read-only collection; no applications or messages'}
    async def prepare(a):
        return search.prepare(a['plan'])
    async def collect(a):
        return progress(await search.collect(a['search_id'], a['plan'], a.get('resume', False)))
    async def status(a):
        return progress(search.status(a['search_id']))
    async def save(a):
        return search.save_profile(a['profile'])
    async def profile(a):
        from .store import Store
        with Store(workflow.database) as store:
            exists = store.db.execute('SELECT 1 FROM current_profile').fetchone()
            return store.get_profile() if exists else {'profile': None, 'next': 'Ask for missing preferences and propose jobs_save_profile for explicit approval.'}
    registry.tools['jobs_profile'].handler = profile
    async def mark(a):
        job = next((item for item in workflow.pipeline()['jobs'] if item['id'] == a['job_id']), None)
        if job is None or a['role'] not in (job['titles'] or ['Title not supplied']):
            raise ValueError('Role label no longer matches the saved job; inspect the pipeline before asking approval again')
        return workflow.mark(a['job_id'], a['stage'], a['reason'])
    registry.tools['jobs_mark'].schema = object_schema({
        'job_id': {'type': 'string'}, 'role': {'type': 'string'},
        'stage': {'type': 'string', 'enum': list(STAGES)}, 'reason': {'type': 'string', 'minLength': 1}},
        ['job_id', 'role', 'stage', 'reason'])
    registry.tools['jobs_mark'].description += '. Repeat a current role title (or Title not supplied) in role so approval shows the human-readable target; host verifies the label.'
    registry.tools['jobs_mark'].handler = mark
    async def searches(a):
        return search.searches()
    async def labels(a):
        from ..web_features import dispatch
        return await dispatch('jobs', {'action': 'gmail-labels'}, config, base)
    for name, description, schema, handler, approval, network, outside in (
        ('jobs_save_profile', 'Propose the user-provided career profile for approval. Evidence contains text and terms only; host generates IDs. Never infer experience or silently save preference changes.',
         object_schema({'profile': {'type': 'object'}}, ['profile']), save, True, False, False),
        ('jobs_prepare_search', 'Save an offline collection proposal. Use only user-requested queries and sources. Plan version 1 sources have id, adapter (himalayas/gmail), query. Himalayas query: keyword/country; Gmail query: label_ids. Limits at most 20 requests,4 pages,50 records,90 wait_seconds,15 request_timeout. No source or model calls. Return the plan for explicit review.',
         object_schema({'plan': plan_schema}, ['plan']), prepare, False, False, False),
        ('jobs_collect', 'Collect the EXACT saved plan after user approval. Repeat search_id and plan from jobs_prepare_search. Read-only sources; no applications, URL following or model calls. Resume only on explicit user request; failures/partial coverage are not empty success.',
         object_schema({'search_id': {'type': 'string'}, 'plan': plan_schema, 'resume': {'type': 'boolean'}}, ['search_id', 'plan']), collect, True, True, True),
        ('jobs_collection_status', 'Inspect a saved collection checkpoint locally; never resumes or contacts sources.',
         object_schema({'search_id': {'type': 'string'}}, ['search_id']), status, False, False, True),
        ('jobs_searches', 'List recent saved search plans and statuses locally. Resolve references such as my last search internally; never ask the user to enter run IDs.',
         object_schema({}, []), searches, False, False, False),
        ('jobs_gmail_labels', 'Look up Gmail label names/IDs with one approved read-only request. Never reads messages or signs in. Use a dedicated user-selected job-alert label.',
         object_schema({}, []), labels, True, True, True),
    ):
        registry.add(Tool(name, description, schema, handler, requires_approval=approval,
                          network=network, private=True, untrusted=outside, timeout=120 if name == 'jobs_collect' else None))
