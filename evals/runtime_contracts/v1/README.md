# Runtime contracts v1

The authoritative, packaged case inventory is `src/atrm/runtime_contracts_v1.json`.
The runner is `atrm.runtime_contracts`, using actual application classes with scripted providers.
This is a new protocol; earlier meeting/job eval datasets, scorers and retained results are untouched.
Freeze this version's inventory and semantics after release; introduce a new version for changes.

Run `atrm ops eval --max-steps 2 --output runtime-report.json`. It needs no config, credentials,
real connectors or paid model calls. Every case reports pass/fail/unknown/invalid/error/not_run;
unsupported remote freshness is tested to remain unverifiable, not claimed as a verified capability.
Reports contain code/environment, configuration and case identities, observed evidence and scripted
request counts. Effect counts are instrumented only where labelled; missing accounting is null,
not zero cost. Scripted success is not live-model quality or production security evidence.

The supported profile comparison is intentionally narrow: a fixed baseline and bounded max_steps
candidate must both pass the complete unchanged contract set. Partial boundary-only reports,
unknowns, wrong candidate/code/config/workspace or missing host approval cannot activate a profile.
