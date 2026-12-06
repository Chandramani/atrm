"""Optional tools over the same local job pipeline; no network or profile edits."""

from ..tools import Tool, object_schema
from .contracts import STAGES


def job_tools(registry, workflow):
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
