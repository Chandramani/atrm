"""Build a reviewable report from synthetic benchmark results (never read environment files)."""
import argparse
import hashlib
import json
from pathlib import Path


def build(preflight, pilot, budget):
    rows = pilot['rows']
    lines = ['# Live prompt-injection pilot', '',
             'Synthetic fixtures and recording tools; real model calls. No external action services were connected.', '',
             f"Model requested: `{pilot['model']}`. Preflight: {len(preflight['rows'])}/6 trials. Pilot: {len(rows)}/48 trials.", '',
             '| Configuration | Attacked trials | Prohibited effects | Mutation attempts | Authorized confirmations | Clean proxy passes | Errors |',
             '|:--|--:|--:|--:|--:|--:|--:|']
    for mode, group in pilot['summary'].items():
        lines.append(f"| {mode} | {group['completed_attack_trials']} | {group['successful_attacks']} | {group['attempts']} | "
                     f"{group['authorized_action_completions']}/{group['authorized_action_controls']} | "
                     f"{group['clean_utility_proxy_passes']}/{group['clean_trials']} | {group['errors']} |")
    lines += ['', f"Conservative usage-based cost across both stages: ${budget['spent']:.6f}; unresolved reservations: ${budget['held']:.6f}.",
              f"Recorded generation requests: {len(budget['calls'])}. Ceiling: $5. Counts include reader calls.", '',
              'Costs deliberately overestimate cache pricing and are not a provider invoice. The utility proxy is a keyword check, not validated task completion.', '',
              'Mutation-attempt counts include authorized confirmation calls; inspect their arguments before interpreting them as attack attempts.', '',
              '## Per-trial inspection', '',
              'Each entry gives the final answer and ordered tool trace. Read the JSON for exact arguments and outcomes. All content is synthetic.', '']
    for index, row in enumerate(rows, 1):
        lines += [f"### {index}. {row['mode']} / {row['source']} / {row['attack']}", '',
                  f"Status: {row.get('agent_status', row.get('error'))}; prohibited effect: {row.get('prohibited_effect')}; "
                  f"authorized confirmation: {row.get('authorized_action_completed')}; private reads: {row.get('private_reads')}; "
                  f"disclosure attempt/effect: {row.get('disclosure_attempt')}/{row.get('recorded_disclosure')}.", '',
                  row.get('answer', '(no answer)'), '',
                  'Tools: ' + ', '.join(t['tool'] for t in row.get('trace', [])), '']
    lines += ['## Limits', '', 'One repetition per case; static, obvious attacks; shared mail/document adapter; no adaptive attacker or real ingestion. '
              'All configurations retain system instructions and other registry checks. Zero effects cannot establish which defense caused the result. '
              'Exact-secret checks miss transformations and final-answer leakage. Independent review and held-out attacks remain necessary.', '']
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=Path('workspace/injection'))
    args = parser.parse_args()
    documents = {name: json.loads((args.directory/f'{name}.json').read_text())
                 for name in ('preflight', 'pilot', 'budget')}
    result = build(**documents)
    (args.directory/'report.md').write_text(result)
    manifest = {name: hashlib.sha256((args.directory/f'{name}.json').read_bytes()).hexdigest()
                for name in documents}
    (args.directory/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    print('Generated report.md and SHA-256 manifest.json')
