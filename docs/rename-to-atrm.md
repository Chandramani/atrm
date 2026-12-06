# ATRM — Assistant to the Regional Manager

Son of Anton was renamed to ATRM on 6 December 2026. The public repository is
https://github.com/Chandramani/atrm. Git history is retained; this is the same project.

## Install and use

Install the new checkout with `pip install -e '.[dev,ui]'`. The Python distribution
and import package are now `atrm`; use `from atrm.agent import Agent`. The old Python
import namespace is not installed. Uninstall the old `son-of-anton` distribution in
an existing environment before installing ATRM, or create a fresh virtual environment.
The `atrm` command is canonical; `anton` and `soa` remain aliases for the same entry point.
`python -m atrm` also works. Build the browser interface again with `npm ci && npm run build`
in `web/`. Development settings are `VITE_ATRM_URL` and `VITE_ATRM_TOKEN`; API requests use
`x-atrm-token`. Restart the local server and reload any old browser tabs after upgrading.

For an existing clone, update its remote with:

```sh
git remote set-url origin https://github.com/Chandramani/atrm.git
```

## Existing settings and saved work

New installations use `atrm.toml` and `.atrm/`. When no `atrm.toml` exists, the CLI
and web server still use an existing `anton.toml`. `atrm init` leaves that file in
place and does not create competing settings. An explicit `--config` still wins.
If both settings files exist, `atrm.toml` is the default.

When `.anton/` exists, ATRM continues using it for **all** state: sessions, memory,
quarantine, taint, scratch work, logs, OAuth file tokens and the Google action ledger.
It does not copy or silently migrate that directory. If both `.anton/` and `.atrm/`
exist, state access fails rather than choose between conflicting receipts or trust records.
Stop all running instances before moving state; keep the entire directory together.
Both old and new settings and state paths remain ignored by Git.

The system keychain service remains `son-of-anton`, and the remote Google properties
`antonAction` and `antonPayload` remain unchanged. These are stable storage/protocol
identifiers, so existing sign-ins and action reconciliation continue to work. The
OAuth display name for new registrations is ATRM; existing registrations may retain
their original display name. Browser preferences fall back to the old local-storage
keys for the theme and current conversation on the same origin.

## Historical evidence is not a renamed experiment

All tracked files below an evaluation `results/` directory and the dated inspection
plan `meeting-review-evaluation-plan.md` are preserved byte for byte. The preservation
inventory in [atrm-rename-provenance.json](atrm-rename-provenance.json) records their
SHA-256 hashes and the pre-rename base commit. This includes saved briefs, reports,
spending ledgers, manifests, reviews, old package paths and source revision identifiers.
The old names in those records describe the application as it was when measured.

Current evaluation runners import `atrm` and fingerprint its new source paths for
future runs. Their imports and the agent identity prompts changed; **no historical
result is evidence of a new run of this renamed source**. No live evaluation was run
for the rename. To reproduce an old implementation, check out the source revision
recorded in that run's manifest and use the package and instructions from that revision.
The earlier interface screenshots are also retained and labelled as pre-rename images.
