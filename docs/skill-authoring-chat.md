# Draft and review a skill in chat

Open **Skills → Draft a skill in chat**. This selects `skill-authoring` and returns
to chat without sending a message. Describe the goal, for example:

> Draft a weekly notes review. Read only the notes I identify, summarize open
> questions and missing evidence, and never send messages or change files.

Chat uses your configured model in normal use. All implementation verification
used scripted responses and mock browser APIs, with no live model or account calls.

## Draft, review, install, then choose when to use

The agent inspects existing skills and the current tool catalog, then proposes
steps and an explicit list of exact tool names. `skills_draft` saves a private
local proposal, not a loadable SKILL.md. Chat drafts require 1–40 distinct known
tools: no empty/unrestricted lists, wildcard patterns, unavailable tools or the
skill-authoring tools themselves. The authoring skill has no generic file-write,
account-connection or execution tool with which to bypass this flow.

Review the proposed instructions and each tool's description, network/private-data
flags and declared approval policy. Existing session allowlists are disclosed.
The review identifies a built-in override or existing user version and lists
added/removed currently registered tools; the original scope patterns remain
visible because patterns can match tools that are currently unavailable. Scope
limits which tools a task can call; it does not grant OAuth scopes, connect an
account, bypass approvals, or make the instructions a sandbox.

`skills_install` requires approval of the exact saved review. Changed instructions,
tool lists or permission metadata need another draft. The backend rechecks the
base skill version and declared current tool contracts before saving. This is not
attestation of remote server implementations or a guarantee against future host
configuration changes. Draft IDs are generated and handled internally.

Installation writes a user skill with the existing clean_skill/save_skill backend.
It does not execute/select the skill, replace the current task's instructions,
or widen the running task's scope. In Skills, deliberately choose **Use** when
ready. That explicit action refreshes only the current idle conversation; busy
conversations must finish or stop first. New conversations also load saved skills.
Removing your override restores a built-in version where one exists.

`skills_drafts` lists the most recent twenty proposal summaries. The agent can
fetch one exact review by its internal reference to resume the discussion, without
asking you to type an ID. Denying installation leaves the draft available for
inspection, not authorization to retry or save by another route.

## Direct editor and local persistence

The direct skill editor, customization and delete controls remain. Saving now asks
you to confirm the reviewed scope; an empty list is explicitly labeled unrestricted
and still retains its historical meaning for direct editing. This broader route
is an intentional user control, not an option for generated chat drafts.

Cooperating direct editors and draft installation share a local lock and atomic
file replacement. Symbolic-link targets are refused. These controls do not fence
arbitrary manual filesystem changes or coordinate distributed writers. The skill
file and draft installation marker live in different stores: a crash after the
file write but before marking the draft installed can leave an uncertain local
installation. Inspect the actual saved skill and prepare a fresh review rather
than assuming no effect or automatically overwriting it. Successful marked replay
is checked against current bytes and does not restore an edited/deleted skill.

Drafts and full reviews remain in private `.atrm/skill-drafts.sqlite` (or the
compatible legacy state directory). They can contain private workflow text;
there is no automatic retention/deletion policy or encryption. No draft belongs
in source control. New draft/catalog tools are excluded from delegated children.

## What the checks establish

Offline tests cover exact-review approval, denial without installation, changed
base/tool contracts, unknown/empty/wildcard tools, built-in overrides, symlink
refusal, replay, and scripted Agent orchestration without self-selection. Browser
fixtures check visible instructions/permissions, direct editing and explicit Use.
They do not establish live model planning quality, semantic safety of authored
instructions or production behavior of a generated skill. Historical evaluation
records remain unchanged.
