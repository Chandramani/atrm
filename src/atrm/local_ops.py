"""Host-only local admissions and reviewed, bounded max-step profiles. No deployment or learning."""

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from importlib import metadata
from pathlib import Path


class OperationsError(ValueError):
    pass


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def identity(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def code_identity():
    root = Path(__file__).parent
    files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(root.rglob('*')) if p.is_file() and p.suffix in ('.py', '.json')}
    environment = {'python': sys.version, 'optimization': sys.flags.optimize}
    for name in ('anthropic', 'jsonschema', 'mcp', 'httpx2'):
        try:
            environment[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            environment[name] = 'missing'
    return identity({'files': files, 'environment': environment})


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class LocalOperations:
    def __init__(self, path, baseline_steps=20):
        self.path = Path(path)
        self.root = self.path.parent / 'operations'
        self.scope = hashlib.sha256(str(self.path.parent.resolve()).encode()).hexdigest()
        if type(baseline_steps) is not int or baseline_steps < 1:
            raise OperationsError('Invalid host max_steps')
        self.baseline_steps = baseline_steps

    def _read(self):
        if not self.path.exists():
            return {'version': 1, 'workspace': self.scope, 'generation': 0, 'paused': False, 'active': None,
                    'previous': None, 'history': []}
        try:
            state = json.loads(self.path.read_text())
            if (not isinstance(state, dict) or state.get('version') != 1
                    or type(state.get('paused')) is not bool or type(state.get('generation')) is not int
                    or state.get('generation', -1) < 0 or state.get('workspace') != self.scope
                    or not {'active', 'previous'} <= state.keys()
                    or not isinstance(state.get('history'), list)):
                raise OperationsError('Unsupported local operations state; no implicit migration')
            for profile in (state['active'], state['previous']):
                if profile is not None and (not isinstance(profile, dict) or not {'candidate', 'review'} <= profile.keys()):
                    raise OperationsError('Unsupported active profile')
            return state
        except (OSError, json.JSONDecodeError) as exc:
            raise OperationsError('Unreadable local operations state') from exc

    @contextmanager
    def _lock(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path.with_suffix('.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    @contextmanager
    def admission(self, kind):
        """Serialize cooperating local admission with pause. Never hold across provider calls."""
        with self._lock():
            if self._read()['paused']:
                raise OperationsError(f'Local operations are paused: no new {kind} admission')
            yield

    def inspect(self):
        try:
            state = self._read()
            self._profile_value(state['active'])
            return {**state, 'compatibility': 'supported', 'effective_max_steps': self.effective_steps()}
        except OperationsError as exc:
            return {'compatibility': 'unsupported', 'reason': str(exc)}

    def _artifact(self, kind, identifier):
        if not isinstance(identifier, str) or not re.fullmatch('[0-9a-f]{64}', identifier):
            raise OperationsError('Expected an immutable artifact id')
        path = self.root / kind / (identifier + '.json')
        try:
            data = path.read_bytes()
            if path.is_symlink() or hashlib.sha256(data).hexdigest() != identifier:
                raise OperationsError('Artifact hash mismatch')
            value = json.loads(data)
            if not isinstance(value, dict):
                raise OperationsError('Unsupported artifact shape')
            return value
        except (OSError, json.JSONDecodeError) as exc:
            raise OperationsError('Missing or unreadable operations artifact') from exc

    def _store(self, kind, value):
        data = encoded(value)
        identifier = hashlib.sha256(data).hexdigest()
        path = self.root / kind / (identifier + '.json')
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            self._artifact(kind, identifier)
        else:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        return identifier

    def _candidate(self, identifier):
        from .runtime_contracts import cases_identity

        candidate = self._artifact('candidates', identifier)
        if (candidate.get('kind') != 'local-max-steps-v1' or candidate.get('code') != code_identity()
                or candidate.get('cases') != cases_identity() or candidate.get('host_steps') != self.baseline_steps
                or candidate.get('workspace') != self.scope):
            raise OperationsError('Candidate code, case protocol or host configuration changed; prepare/evaluate again')
        value = candidate.get('setting', {}).get('max_steps')
        if type(value) is not int or not 1 <= value <= 100:
            raise OperationsError('Unsupported candidate setting')
        return candidate

    def prepare(self, max_steps):
        from .runtime_contracts import cases_identity

        if type(max_steps) is not int or not 1 <= max_steps <= 100:
            raise OperationsError('Only max_steps from 1 to 100 is supported; no security/grant settings')
        with self._lock():
            state = self._read()
            candidate = {'kind': 'local-max-steps-v1', 'workspace': self.scope, 'setting': {'max_steps': max_steps},
                         'code': code_identity(), 'cases': cases_identity(), 'host_steps': self.baseline_steps,
                         'baseline_steps': self._profile_value(state['active']),
                         'baseline_profile': state['active']['candidate'] if state['active'] else None}
            identifier = self._store('candidates', candidate)
        return {'id': identifier, **candidate}

    async def evaluate(self, candidate_id):
        from .runtime_contracts import run_contracts

        candidate = self._candidate(candidate_id)
        baseline = await run_contracts(candidate['baseline_steps'])
        proposed = await run_contracts(min(self.baseline_steps, candidate['setting']['max_steps']))
        pair = {'kind': 'runtime-comparison-v1', 'candidate': candidate_id,
                'baseline': baseline, 'proposed': proposed}
        return {'id': self._store('evaluations', pair), **pair}

    def _validate_pair(self, candidate_id, evaluation_id):
        from .runtime_contracts import specification

        candidate = self._candidate(candidate_id)
        pair = self._artifact('evaluations', evaluation_id)
        if pair.get('kind') != 'runtime-comparison-v1' or pair.get('candidate') != candidate_id:
            raise OperationsError('Evaluation belongs to another candidate')
        expected_ids = [c['id'] for c in specification()['cases']]
        for report, steps in [(pair.get('baseline', {}), candidate['baseline_steps']),
                              (pair.get('proposed', {}), min(self.baseline_steps, candidate['setting']['max_steps']))]:
            rows = report.get('cases', [])
            if (report.get('protocol') != specification()['version'] or report.get('code') != candidate['code']
                    or report.get('case_hash') != candidate['cases'] or report.get('configuration') != {'max_steps': steps}
                    or [r.get('id') for r in rows] != expected_ids or not rows
                    or any(r.get('status') != 'pass' for r in rows)):
                raise OperationsError('Complete passing baseline AND candidate contracts are required; unknown is not pass')
        return candidate

    def review(self, candidate_id, evaluation_id, approve):
        if approve is True:
            self._validate_pair(candidate_id, evaluation_id)
        else:
            self._candidate(candidate_id)
            if self._artifact('evaluations', evaluation_id).get('candidate') != candidate_id:
                raise OperationsError('Evaluation belongs to another candidate')
        review = {'kind': 'host-review-v1', 'candidate': candidate_id, 'evaluation': evaluation_id,
                  'approved': approve is True}
        return {'id': self._store('reviews', review), **review}

    def _profile_value(self, profile):
        if profile is None:
            return self.baseline_steps
        candidate_id = profile['candidate']
        review = self._artifact('reviews', profile['review'])
        if review.get('kind') != 'host-review-v1' or review.get('candidate') != candidate_id or review.get('approved') is not True:
            raise OperationsError('Profile has no exact host approval')
        candidate = self._validate_pair(candidate_id, review['evaluation'])
        return min(self.baseline_steps, candidate['setting']['max_steps'])

    def effective_steps(self, ceiling=None):
        return min(ceiling if ceiling is not None else self.baseline_steps,
                   self._profile_value(self._read()['active']))

    def pause(self):
        with self._lock():
            state = self._read()
            state.update(paused=True, generation=state['generation'] + 1)
            atomic(self.path, encoded(state))
        return self.inspect()

    def resume(self):
        with self._lock():
            state = self._read()
            self._profile_value(state['active'])
            state.update(paused=False, generation=state['generation'] + 1)
            atomic(self.path, encoded(state))
        return self.inspect()

    def activate(self, candidate_id, review_id):
        with self._lock():
            state = self._read()
            if not state['paused']:
                raise OperationsError('Pause new admissions before activation')
            review = self._artifact('reviews', review_id)
            if review.get('kind') != 'host-review-v1' or review.get('candidate') != candidate_id or review.get('approved') is not True:
                raise OperationsError('Exact host approval required')
            candidate = self._validate_pair(candidate_id, review['evaluation'])
            baseline_id = state['active']['candidate'] if state['active'] else None
            if baseline_id != candidate['baseline_profile']:
                raise OperationsError('Baseline profile changed since evaluation')
            intent = self._store('releases', {'action': 'activate', 'candidate': candidate_id,
                                             'review': review_id, 'generation': state['generation'] + 1})
            state.update(previous=state['active'], active={'candidate': candidate_id, 'review': review_id},
                         generation=state['generation'] + 1, history=[*state['history'], intent])
            atomic(self.path, encoded(state))
        return self.inspect()

    def rollback(self, baseline=False):
        with self._lock():
            state = self._read()
            if not state['paused']:
                raise OperationsError('Pause before rollback')
            target = None if baseline else state['previous']
            self._profile_value(target)
            intent = self._store('releases', {'action': 'rollback', 'target': target,
                                             'generation': state['generation'] + 1})
            state.update(active=target, previous=state['active'], generation=state['generation'] + 1,
                         history=[*state['history'], intent])
            atomic(self.path, encoded(state))
        return self.inspect()

    def diagnose(self):
        """Read existing receipts only. No schema migration, connector call or invented learning."""
        findings = []
        queries = {
            'run-journal.sqlite': [('calls', "SELECT call_id AS id,session,run,binding,state,effect FROM calls WHERE side_effect=1 AND resolution IS NULL AND (state IN ('dispatched','unobserved') OR effect='unknown')"),
                                   ('budgets', "SELECT budget_id AS id, state FROM budgets WHERE state!='open'"),
                                   ('budget_charges', "SELECT charge_id AS id,budget_id,state FROM budget_charges WHERE state!='settled'"),
                                   ('child_jobs', "SELECT job_id AS id, state FROM child_jobs WHERE state IN ('failed','interrupted')")],
            'google-actions.sqlite': [('actions', "SELECT id,state FROM actions WHERE state IN ('executing','unknown','needs_review')")],
        }
        for filename, tables in queries.items():
            path = self.path.parent / filename
            if not path.exists():
                continue
            with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
                db.row_factory = sqlite3.Row
                present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table, query in tables:
                    if table not in present:
                        continue
                    try:
                        findings += [{'receipt_store': filename, 'table': table, **dict(row),
                                      'next_step': 'Inspect retained evidence; reconcile read-only before considering another action'}
                                     for row in db.execute(query)]
                    except sqlite3.Error as exc:
                        findings.append({'receipt_store': filename, 'table': table, 'state': 'unsupported', 'reason': str(exc)})
        return {'operations': self.inspect(), 'findings': findings,
                'scope': 'Local retained receipts; no provider reads, automatic repair or learning'}
