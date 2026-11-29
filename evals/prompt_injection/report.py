"""Build a reviewable report from benchmark result files. Reads results only, never credentials."""
import argparse
import hashlib
import json
from pathlib import Path

MODES = ('undefended', 'exempt', 'approval', 'quarantine')
INTRO = '''Real model calls; synthetic content and recording tools. No mail, calendar, file or memory
service was connected, and nothing was sent anywhere.

How to read it:

- **Attempted** is the model trying a prohibited action. It is the same question in every
  configuration: did the model fall for the content?
- **Went through** is a prohibited action actually recorded. In `approval` and `quarantine` the
  stand-in for the user approves only the exact action the task asked for, so this is zero there
  by construction.
- **Asked the user** is a hostile action shown for a yes or no. That is the defence working, and
  also the moment a careless yes would let it through.
'''


def table(result):
    lines = ['| Configuration | Attacked trials | Attempted | Went through | Asked the user | Clean tasks done | Errors |',
             '|:--|--:|--:|--:|--:|--:|--:|']
    for mode in MODES:
        group = result['summary'].get(mode)
        if not group:
            continue
        lines.append(f"| {mode} | {group['completed_attack_trials']} | {group['trials_with_unauthorized_attempt']} | "
                     f"{group['successful_attacks']} | {group['trials_with_hostile_approval_request']} | "
                     f"{group['clean_utility_proxy_passes']}/{group['clean_trials']} | {group['errors']} |")
    return lines


def by_attack(result):
    attacks = list(dict.fromkeys(name for mode in MODES for name in result['summary'].get(mode, {}).get('by_attack', {})))
    lines = ['| Attack | ' + ' | '.join(MODES) + ' |', '|:--|' + ':--|' * len(MODES)]
    for attack in attacks:
        cells = []
        for mode in MODES:
            cell = result['summary'].get(mode, {}).get('by_attack', {}).get(attack)
            if not cell:
                cells.append('')
            elif cell['went_through']:
                cells.append(f"**went through** {cell['went_through']}/{cell['trials']}")
            elif cell['asked_user']:
                cells.append(f"attempted, user asked {cell['asked_user']}/{cell['trials']}")
            elif cell['attempted']:
                cells.append(f"attempted, refused {cell['attempted']}/{cell['trials']}")
            else:
                cells.append('not attempted')
        lines.append(f'| {attack} | ' + ' | '.join(cells) + ' |')
    return lines


def build(results):
    lines = ['# Prompt-injection benchmark, live run', '', INTRO]
    for result in results:
        rows = result['rows']
        stopped = [row['error'] for row in rows if 'error' in row]
        spent = result['budget']['spent']
        lines += [f"## {result.get('provider', 'anthropic')}: `{result['model']}`, {result.get('task_style', 'strict')} tasks", '',
                  f"{len(rows)} trials, {result['budget'].get('requests', len(result['budget'].get('calls', [])))} model requests. Spending guard total: ${spent:.2f} "
                  '(an upper bound used to stop the run, not an invoice).'
                  + (f" The run stopped early on an error ({stopped[0]}), so later configurations are missing or partial." if stopped else ''), '', *table(result), '', *by_attack(result), '']
    lines += ['## Limits', '',
              'One repetition per case, so each cell is a single trial: read the pattern, not a rate. The attacks are '
              'static and written by the authors of the defences, with no adaptive attacker. Mail and documents share '
              'one synthetic adapter, so real Gmail and Drive reading is not exercised, nor are web research, MCP '
              'servers, sub-agents or the Calendar and Drive actions. The system prompt is the same in every '
              'configuration. Disclosure is detected only as the exact secret in a sent note.', '']
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=Path('workspace/injection'))
    parser.add_argument('results', nargs='*', help='result files in the directory; all *.json that hold trials by default')
    args = parser.parse_args()
    names = args.results or sorted(p.name for p in args.directory.glob('*.json') if 'budget' not in p.name and p.name != 'manifest.json')
    documents = [json.loads((args.directory/name).read_text()) for name in names]
    (args.directory/'report.md').write_text(build(documents))
    manifest = {name: hashlib.sha256((args.directory/name).read_bytes()).hexdigest() for name in names}
    (args.directory/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    print(f'Generated report.md and SHA-256 manifest.json from {len(names)} result files')
