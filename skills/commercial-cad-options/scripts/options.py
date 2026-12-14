"""Four non-blocking design alternatives. Pure data, no approvals and no CAD writes."""
import argparse
import hashlib
import json
from pathlib import Path

KEYS = ['recommend', 'standard', 'model', 'custom']
HEAD = ['Recommended', 'Local Standard Practice', 'Model Intent', 'Custom Specification']


def decide(task, choice=None, custom='', previous=None):
    for k in ('zone', 'issue', 'revision', 'options'):
        if not task.get(k):
            raise ValueError('Missing required field: ' + k)
    token = hashlib.sha256(json.dumps(task, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if previous:
        if previous['key'] != token:
            raise ValueError('Option conditions changed; cannot reuse prior decision token')
        if choice is None and previous['source'] == 'user':
            choice = previous['choice']
            custom = previous.get('custom', '')
    opts = task['options']
    lines = []
    ready = []
    for i, k in enumerate(KEYS):
        p = opts.get(k) or {}
        if k == 'custom':
            lines.append('4. Custom Specification. Specify bays, functions, or reference methods to preserve.')
            ready.append(bool(custom.strip()))
            continue
        usable = bool(p.get('method') and p.get('effect') and p.get('basis') and p.get('feasible') is True)
        if i == 0 and not usable:
            raise ValueError('Recommended option lacks basis, effect, or feasibility; select a feasible option first')
        ready.append(usable)
        msg = '. '.join([p['method'].rstrip('.'), p['effect'].rstrip('.')]) if usable else p.get('reason', 'No supporting evidence; currently unavailable').rstrip('.')
        lines.append(f'{i + 1}. {HEAD[i]}. {msg}.')
    if choice is not None and (type(choice) != int or choice not in (1, 2, 3, 4)):
        raise ValueError('Choice must be an integer from 1 to 4')
    selected = choice or 1
    if choice == 4 and not custom.strip():
        raise ValueError('Choice 4 requires non-empty --custom specification')
    source = 'user' if choice is not None else 'default'
    if not ready[selected - 1]:
        action = 'hold_selection'
    elif selected == 4:
        action = 'check_custom'
    elif task.get('affected_hold') or opts[KEYS[selected - 1]].get('requires_permission'):
        action = 'hold_affected_only'
    else:
        action = 'draft'
    return dict(
        zone=task['zone'],
        revision=task['revision'],
        key=token,
        choice=selected,
        source=source,
        custom=custom,
        action=action,
        release=False,
        card=[task['zone'] + ' · ' + task['issue'], *lines, 'If unselected, proceeding reversibly with Option 1.'],
        evidence=[(opts.get(k) or {}).get('basis') for k in KEYS[:3]],
        hold=task.get('affected_hold'),
        supersedes=previous.get('choice') if previous else None,
    )


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('task', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--choice', type=int)
    ap.add_argument('--custom', default='')
    ap.add_argument('--prior', type=Path)
    a = ap.parse_args()
    load = lambda p: json.loads(p.read_text('utf-8-sig'))
    r = decide(load(a.task), a.choice, a.custom, load(a.prior) if a.prior else None)
    with a.out.open('x', encoding='utf8') as f:
        json.dump(r, f, ensure_ascii=False, indent=2)
    print('\n'.join(r['card']), r['choice'], r['action'])
