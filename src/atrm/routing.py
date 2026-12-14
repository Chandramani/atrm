"""Conservative, local intent routing. Select existing skills; never change their scopes."""
import hashlib
import json
import re
import uuid


def revision(skill):
    return hashlib.sha256(json.dumps({k: skill.get(k) for k in ('description', 'instructions', 'tools', 'builtin')},
                                    sort_keys=True).encode()).hexdigest()


def words(text):
    # Pasted quoted/code material is not a routing directive. This is lexical hygiene,
    # not semantic injection detection or a general document parser.
    text = re.sub(r'```.*?```', '', text, flags=re.S)
    return ' '.join(line for line in text.lower().splitlines() if not line.lstrip().startswith('>'))


def intents(task):
    text = words(task)
    def has(pattern):
        return re.search(pattern, text) is not None
    hits, topics = set(), set()
    if has(r'\b(jobs?|roles?|openings?|vacancies|shortlist)\b'):
        topics.add('job-search')
        if has(r'\b(find|search|look|collect|import|track|shortlist|reject|interested)\b|job search'):
            hits.add('job-search')
    if has(r'\b(memory|memories|preferences?|remember|forget)\b'):
        topics.add('memory-review')
        if has(r'\b(remember|forget|inspect|review|correct|save|change|update|delete)\b'):
            hits.add('memory-review')
    if has(r'\b(runtime|step limit|max_steps|admissions?)\b'):
        topics.add('runtime-review')
        if has(r'\b(inspect|explain|show|review|compare|prepare|change|reduce|pause|resume|activate|rollback|limit)\b'):
            hits.add('runtime-review')
    if has(r'\b(recovery|interrupted|uncertain|unknown outcome|failed run|budgets?)\b'):
        topics.add('recovery-review')
        if has(r'\b(inspect|explain|review|check|recover|resume|resolve|show)\b'):
            hits.add('recovery-review')
    if has(r'\bskills?\b'):
        topics.add('skill-authoring')
        if has(r'\b(create|write|edit|change|draft|update|build|install)\b'):
            hits.add('skill-authoring')
    if has(r'\b(calendar|meetings?|events?|drive)\b') and has(r'\b(create|schedule|reschedule|cancel|move|replace|trash|write|save|delete|update)\b'):
        hits.add('google-actions')
        topics.add('google-actions')
    if has(r'\b(google|gmail|calendar|drive|mcp|connections?|connectors?)\b'):
        topics.add('connection-guide')
        if has(r'\b(connect|connection|setup|set up|sign in|oauth|permissions?|capabilities|access)\b'):
            hits.add('connection-guide')
    if has(r'\b(daily brief|today.s brief|meeting brief)\b'):
        topics.add('daily-brief')
        if has(r'\b(prepare|build|write|give|show|make)\b'):
            hits.add('daily-brief')
            # A local brief is not a Drive/Calendar action just because its meeting is mentioned.
            if not has(r'\b(drive|calendar|schedule|reschedule|cancel|trash|delete)\b'):
                hits.discard('google-actions')
    if has(r'\b(weekly review|week.s notes|week.s priorities)\b'):
        hits.add('weekly-review')
        topics.add('weekly-review')
    if has(r'\b(research|summarize|answer)\b') and has(r'\bfolder\b'):
        hits.add('research-folder')
        topics.add('research-folder')
    if has(r'\bgoogle\b') and not hits:
        topics.add('google-actions')
    return hits, topics


class SkillRouter:
    def __init__(self):
        self.pending = None
        self.current = None

    def select(self, task, skills, override=None, mode='auto', choice=None):
        if mode not in ('auto', 'manual'):
            raise ValueError('Routing mode must be auto or manual')
        if choice is None and self.pending and not override and mode == 'auto':
            named = re.sub(r'^use\s+', '', task.strip().lower()).rstrip('.!?')
            if named in self.pending['versions']:
                choice = {'request_id': self.pending['request_id'], 'skill': named}
        # A choice resumes only the exact pending request, not the visible button's new message.
        if choice is not None:
            pending = self.pending
            self.pending = None
            if (not isinstance(choice, dict) or set(choice) != {'request_id', 'skill'} or not pending
                    or choice['request_id'] != pending['request_id'] or choice['skill'] not in pending['versions']):
                raise ValueError('This workflow choice is stale. Restate the original request.')
            selected = choice['skill']
            if selected not in skills or revision(skills[selected]) != pending['versions'][selected]:
                raise ValueError('The skill changed after clarification. Restate the request and review it again.')
            task = pending['task'] + f'\n\nThe user chose {selected} for this request. Handle only that workflow; defer other workflows.'
            return self._selected(task, selected, 'chosen', skills)
        self.pending = None
        if override:
            if override not in skills:
                raise ValueError('Unknown skill; choose an available workflow')
            return self._selected(task, override, 'manual', skills)
        if mode == 'manual':
            return self._selected(task, None, 'manual_general', skills)
        hits, topics = intents(task)
        # Users can discover any installed skill, but automatic execution only follows
        # bundled, bounded definitions. A user override is never silently auto-activated.
        eligible = {name for name, skill in skills.items() if skill.get('builtin') and skill.get('tools')}
        negated = bool(re.search(r'\b(do not|don.t|never|not now)\b', words(task)))
        if len(hits) == 1 and hits <= eligible and not negated:
            return self._selected(task, next(iter(hits)), 'automatic', skills)
        followup = bool(re.fullmatch(r'\s*(yes|ok|okay|continue|go ahead|do that|same again)[.!? ]*', task.lower()))
        followup = followup or (len(task.split()) <= 10 and bool(re.search(r'\b(it|that|them|those|same|again)\b', words(task))))
        wanted = hits or topics
        if wanted or followup:
            candidates = sorted(wanted & skills.keys()) or sorted(skills)
            return self._clarify(task, skills, candidates, 'overlapping_workflows' if len(hits) > 1 else 'needs_intent')
        # Explicit skill names are discoverable even when custom/overridden. Confirm first.
        meaningful = set(re.findall(r'[a-z]{3,}', words(task))) - {'the', 'this', 'that', 'for', 'with', 'and', 'please', 'can', 'you', 'help', 'how', 'what', 'from'}
        named = [name for name, skill in skills.items() if name in task.lower() or (not skill.get('builtin') and
                 len(meaningful & set(re.findall(r'[a-z]{3,}', name.replace('-', ' ') + ' ' + skill['description'].lower()))) >= 2)]
        if named:
            return self._clarify(task, skills, sorted(named), 'confirm_named_workflow')
        return self._selected(task, None, 'general', skills)

    def _selected(self, task, selected, status, skills):
        skill = skills.get(selected) if selected else None
        self.current = {'status': status, 'skill': selected,
                        'description': skill['description'] if skill else 'General assistant',
                        'tools': skill.get('tools') if skill else None,
                        'reason': 'Existing tool scope and approvals still apply. No permission granted by routing.'}
        return self.current, task, selected

    def _clarify(self, task, skills, candidates, reason):
        identifier = uuid.uuid4().hex
        self.pending = {'request_id': identifier, 'task': task,
                        'versions': {name: revision(skills[name]) for name in candidates}}
        self.current = {'status': 'clarify', 'skill': None, 'request_id': identifier, 'reason': reason,
                        'message': 'Which workflow should handle this request? Choose one below, select a manual override, or restate the task. Nothing has run.',
                        'choices': [{'name': name, 'description': skills[name]['description'], 'tools': skills[name].get('tools')}
                                    for name in candidates]}
        return self.current, task, None
