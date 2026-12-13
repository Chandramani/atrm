"""Chat-led preparation over LocalOperations; admission controls stay host-owned."""
from .local_ops import LocalOperations, OperationsError, encoded
from .paths import state_dir
from .tools import Tool, object_schema


class RuntimeControls:
    def __init__(self, config, base):
        self.ops = LocalOperations(state_dir(base) / 'operations.json', config.get('max_steps', 20))

    def candidate(self, identifier):
        value = self.ops._candidate(identifier)
        return {'candidate_id': identifier, 'requested_max_steps': value['setting']['max_steps'],
                'effective_max_steps': min(value['host_steps'], value['setting']['max_steps']),
                'baseline_max_steps': value['baseline_steps'], 'host_max_steps': value['host_steps'],
                'baseline_profile': value['baseline_profile']}

    def comparison(self, candidate_id, comparison_id):
        candidate = self.candidate(candidate_id)
        pair = self.ops._artifact('evaluations', comparison_id)
        if pair.get('kind') != 'runtime-comparison-v1' or pair.get('candidate') != candidate_id:
            raise OperationsError('Comparison belongs to another candidate')
        eligible, reason = True, None
        try:
            self.ops._validate_pair(candidate_id, comparison_id)
        except OperationsError as exc:
            eligible, reason = False, str(exc)
        return {**candidate, 'comparison_id': comparison_id,
                'baseline_counts': pair.get('baseline', {}).get('counts'),
                'proposed_counts': pair.get('proposed', {}).get('counts'),
                'eligible_for_review': eligible, 'reason': reason,
                'scope': 'Fixed scripted runtime contracts only; not live-model quality or general reliability.'}

    def inspect(self):
        data = self.ops.diagnose()
        artifacts, truncated = {}, {}
        for kind in ('candidates', 'evaluations', 'reviews'):
            paths = sorted((self.ops.root / kind).glob('*.json'))
            truncated[kind] = len(paths) > 50
            rows = []
            for path in paths[:50]:
                identifier = path.stem
                try:
                    value = self.ops._artifact(kind, identifier)
                    if kind == 'candidates':
                        row = self.candidate(identifier)
                    elif kind == 'evaluations':
                        row = self.comparison(value.get('candidate'), identifier)
                    else:
                        if value.get('kind') != 'host-review-v1':
                            raise OperationsError('Unsupported review')
                        row = {**self.comparison(value.get('candidate'), value.get('evaluation')),
                               'review_id': identifier, 'approved': value.get('approved') is True}
                    review = self.comparison(value['candidate'], value['evaluation']) if kind == 'reviews' else row
                    rows.append({**row, 'review': review, 'compatible': True})
                except (OperationsError, TypeError, KeyError) as exc:
                    rows.append({'artifact_id': identifier, 'compatible': False, 'reason': str(exc)})
            artifacts[kind] = rows
        return {**data, **artifacts, 'truncated': truncated,
                'effects': 'Local inspection only. No checks run, state change, provider or model call.',
                'controls': 'operations',
                'limits': 'Only max_steps proposals, offline comparison and exact review are available in chat. Pause, resume, activation and rollback use direct Runtime controls.'}

    def prepare(self, max_steps):
        value = self.ops.prepare(max_steps)
        review = self.candidate(value['id'])
        return {**review, 'review': review, 'status': 'proposal_saved',
                'effects': 'Saved an immutable local proposal only. No checks run or runtime limits changed.'}

    async def compare(self, candidate_id, expected):
        if encoded(expected) != encoded(self.candidate(candidate_id)):
            raise OperationsError('Proposal changed; inspect the exact candidate before comparison')
        value = await self.ops.evaluate(candidate_id)
        review = self.comparison(candidate_id, value['id'])
        return {**review, 'review': review, 'status': 'comparison_saved',
                'effects': 'Saved scripted offline comparison only. No live provider/model calls, review or activation.'}

    def review(self, candidate_id, comparison_id, decision, expected):
        current = self.comparison(candidate_id, comparison_id)
        if encoded(expected) != encoded(current):
            raise OperationsError('Review differs from current exact proposal/comparison; inspect again')
        value = self.ops.review(candidate_id, comparison_id, decision == 'approve')
        return {**current, 'review_id': value['id'], 'approved': value['approved'],
                'status': 'review_recorded',
                'effects': 'Recorded exact review only. Use direct Runtime controls to pause, activate or restore a profile; no admission policy changed.'}


def runtime_tools(registry, config, base):
    controls = RuntimeControls(config, base)

    async def inspect(a):
        return controls.inspect()

    async def prepare(a):
        return controls.prepare(a['max_steps'])

    async def compare(a):
        return await controls.compare(a['candidate_id'], a['review'])

    async def review(a):
        return controls.review(a['candidate_id'], a['comparison_id'], a['decision'], a['review'])

    identifier = {'type': 'string', 'pattern': '^[0-9a-f]{64}$'}
    for name, description, schema, handler, approval in (
        ('runtime_inspect', 'Inspect local runtime limits, pause state, findings and saved proposals/comparisons/reviews. Read-only; resolve IDs internally. Incompatible evidence is not usable approval. No checks or calls run.',
         object_schema({}, []), inspect, False),
        ('runtime_prepare', 'Prepare only a user-requested max_steps proposal locally. Explain requested versus effective limit, clamped to host ceiling. No activation, permissions or code changes.',
         object_schema({'max_steps': {'type': 'integer', 'minimum': 1, 'maximum': 100}}, ['max_steps']), prepare, False),
        ('runtime_compare', 'Only on explicit user request, run existing fixed offline runtime contracts for this saved candidate and baseline. No live providers or models. Local evidence writes; approval required. No activation.',
         object_schema({'candidate_id': identifier, 'review': {'type': 'object'}}, ['candidate_id', 'review']), compare, True),
        ('runtime_review', 'Record the exact user-reviewed decision on a saved proposal/comparison. Repeat its complete unchanged comparison review. Approval does not activate. Unknown/incomplete/failed evidence cannot be approved.',
         object_schema({'candidate_id': identifier, 'comparison_id': identifier,
                        'decision': {'type': 'string', 'enum': ['approve', 'reject']}, 'review': {'type': 'object'}},
                       ['candidate_id', 'comparison_id', 'decision', 'review']), review, True),
    ):
        registry.add(Tool(name, description, schema, handler, requires_approval=approval, private=True, untrusted=True))
