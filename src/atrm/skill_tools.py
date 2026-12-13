"""Durable, reviewed skill proposals; no automatic selection or execution."""
import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from fnmatch import fnmatchcase
from pathlib import Path

from .skills import SkillError, clean_skill, load_skills, save_skill, skill_lock, skill_revision
from .tools import Tool, object_schema


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class SkillDrafts:
    def __init__(self, path, directory, registry):
        self.path, self.directory, self.registry = Path(path), Path(directory), registry

    def db(self):
        if self.path.is_symlink():
            raise SkillError('Draft database cannot be a symbolic link')
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.path)
        self.path.chmod(0o600)
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE IF NOT EXISTS skill_drafts (id TEXT PRIMARY KEY, payload TEXT NOT NULL, installed INTEGER NOT NULL DEFAULT 0)')
        return db

    def tools(self):
        return {name: {'name': name, 'description': tool.description,
                       'approval_required': tool.requires_approval, 'network': tool.network,
                       'private': tool.private, 'outside_content': tool.untrusted, 'session_allowlisted': name in self.registry.auto_approve or name in self.registry.confirmed,
                       'contract': digest({'definition': tool.definition(), 'approval': tool.requires_approval,
                                           'network': tool.network, 'private': tool.private,
                                           'outside': tool.untrusted, 'quarantine': tool.quarantine,
                                           'allowed_hosts': tool.allowed_hosts, 'timeout': tool.timeout})}
                for name, tool in self.registry.tools.items() if not name.startswith('skills_')}

    def inspect(self, name=None):
        skills = load_skills(self.directory)
        selected = skills.get(name) if name else None
        if name and selected is None:
            raise SkillError('Unknown skill; inspect available names first')
        return {'skills': [{'name': key, 'description': value['description'], 'builtin': value['builtin'],
                            'tools': value['tools'], 'unrestricted': value['tools'] is None}
                           for key, value in sorted(skills.items())],
                'selected': {'name': name, 'instructions': selected['instructions'],
                             'description': selected['description'], 'tools': selected['tools'], 'builtin': selected['builtin']} if selected else None,
                'available_tools': list(self.tools().values()),
                'note': 'Tool selection narrows task scope; it does not grant account access or bypass approvals.'}

    def prepare(self, given):
        if not isinstance(given, dict) or set(given) != {'name', 'description', 'instructions', 'tools'}:
            raise SkillError('Draft requires only name, description, instructions and explicit tools')
        names = given['tools']
        catalog = self.tools()
        if (not isinstance(names, list) or not names or len(names) > 40
                or not all(isinstance(name, str) for name in names) or len(set(names)) != len(names)):
            raise SkillError('Choose 1 to 40 distinct exact tool names; an empty list would allow every tool')
        if any('*' in name or name not in catalog for name in names):
            raise SkillError('Choose exact currently registered tools; no wildcard, unknown or authoring tools')
        if not all(isinstance(given[key], str) for key in ('name', 'description', 'instructions')):
            raise SkillError('Name, description and instructions must be text')
        name, text = clean_skill(given)
        with skill_lock(self.directory):
            before = self.inspect(name)['selected'] if name in load_skills(self.directory) else None
            base_revision = skill_revision(self.directory, name)
        previous = {tool for tool in self.registry.tools if before and (before['tools'] is None or any(fnmatchcase(tool, pattern) for pattern in before['tools']))}
        review = {'name': name, 'description': ' '.join(given['description'].split()),
                  'instructions': given['instructions'].strip(), 'tools': list(names),
                  'before': before, 'base_revision': base_revision,
                  'added_tools': sorted(set(names) - previous), 'removed_tools': sorted(previous - set(names)),
                  'permissions': [catalog[tool] for tool in names],
                  'unrestricted_before': before is not None and before['tools'] is None,
                  'effects': 'Save a user skill only after approval; does not select/run it or grant new account permissions'}
        identifier = uuid.uuid4().hex
        with closing(self.db()) as db, db:
            db.execute('INSERT INTO skill_drafts(id,payload) VALUES (?,?)', (identifier, json.dumps(review)))
        return {'draft_id': identifier, 'review': review, 'status': 'draft_only'}

    def drafts(self, identifier=None):
        if not self.path.exists():
            return {'drafts': []}
        with closing(self.db()) as db, db:
            if identifier:
                row = db.execute('SELECT * FROM skill_drafts WHERE id=?', (identifier,)).fetchone()
                if row is None:
                    raise SkillError('Unknown draft; inspect the saved draft list')
                return {'draft_id': row['id'], 'review': json.loads(row['payload']),
                        'status': 'installed' if row['installed'] else 'draft_only'}
            return {'drafts': [{'draft_id': row['id'], 'name': json.loads(row['payload'])['name'],
                                'status': 'installed' if row['installed'] else 'draft_only'}
                               for row in db.execute('SELECT * FROM skill_drafts ORDER BY rowid DESC LIMIT 20')]}

    def install(self, identifier, review):
        with closing(self.db()) as db, db:
            row = db.execute('SELECT * FROM skill_drafts WHERE id=?', (identifier,)).fetchone()
            if row is None or review != json.loads(row['payload']):
                raise SkillError('Approval must match the exact saved draft; changed text/permissions need a new draft')
            catalog = self.tools()
            if any(catalog.get(permission['name']) != permission for permission in review['permissions']):
                raise SkillError('Tool contracts changed; inspect and draft again before approval')
            name, text = clean_skill({key: review[key] for key in ('name', 'description', 'instructions', 'tools')})
            if row['installed']:
                expected = hashlib.sha256(text.encode()).hexdigest()
                if skill_revision(self.directory, name) != expected:
                    raise SkillError('Installed skill changed; do not replay an old installation')
                return {'name': name, 'status': 'already_installed', 'active': False}
            save_skill(self.directory, name, text, expected_revision=review['base_revision'])
            db.execute('UPDATE skill_drafts SET installed=1 WHERE id=?', (identifier,))
        return {'name': name, 'status': 'installed_not_selected', 'active': False,
                'next': 'Explicitly choose Use in Skills (or start a new conversation with this skill). Current task permissions are unchanged.'}


def skill_tools(registry, directory, database):
    drafts = SkillDrafts(database, directory, registry)
    async def inspect(a):
        return drafts.inspect(a.get('name'))
    async def prepare(a):
        return drafts.prepare(a['skill'])
    async def listed(a):
        return drafts.drafts(a.get('draft_id'))
    async def install(a):
        return drafts.install(a['draft_id'], a['review'])
    for name, description, schema, handler, approval, outside in (
        ('skills_inspect', 'Inspect available skills and current tool permissions. Read one selected skill to propose edits; no installation or activation.',
         object_schema({'name': {'type': 'string'}}, []), inspect, False, True),
        ('skills_draft', 'Save an offline draft only. skill has name, description, instructions and 1-40 exact known tool names. No wildcards, empty/unrestricted lists or authoring tools. Inspect first; propose only user-requested behavior.',
         object_schema({'skill': {'type': 'object'}}, ['skill']), prepare, False, False),
        ('skills_drafts', 'List recent saved draft summaries; pass an internal draft_id to inspect one exact review. Internal IDs never need user entry.',
         object_schema({'draft_id': {'type': 'string'}}, []), listed, False, True),
        ('skills_install', 'Install the EXACT saved draft only after user reviews instructions, prior version and tool permissions. Repeat draft_id/review unchanged. Does not run/select the skill or grant external permissions. Do not bypass rejection via files or another tool.',
         object_schema({'draft_id': {'type': 'string'}, 'review': {'type': 'object'}}, ['draft_id', 'review']), install, True, False),
    ):
        registry.add(Tool(name, description, schema, handler, requires_approval=approval, private=True, untrusted=outside))
