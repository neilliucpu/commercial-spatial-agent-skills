"""Low-context runner for local CAD tasks. Takes explicit stages. Does not auto-edit drawings."""
from pathlib import Path
import json
import os
import runpy
import sys

root = Path(__file__).resolve().parents[2]
TOOLS = {
    'viewplan': ('plan', 'viewplan.py', '<view_task.json> <new_dir>'),
    'setcheck': ('review', 'setcheck.py', '<set_task.json> <new_result.json>'),
    'new-run': ('plan', 'new_run.py', '<new_output_dir>'),
    'depth': ('review', 'depth.py', '<task.json> <new_result.json>'),
    'translate': ('translation', 'model_plan.py', '<manifest.json> <new_dir>'),
    'review': ('review', 'ledger.py', '<task.json|DWG|DXF|PDF> <new_dir>'),
    'resume': ('review', 'ledger.py', '<existing_dir> [--entries <batch.json>]'),
    'labels': ('plan', 'read_labels.py', '<draft.dxf> <labels.json> [rooms.json]'),
    'uses': ('room-use', 'uses.py', '<draft.dxf|labels.json> <rooms.json> <uses.json>'),
    'options': ('options', 'options.py', '<question.json> <decision.json> [--choice 1..4] [--custom text] [--prior old.json]'),
    'strip': ('plan', 'trial_strip.py', '<strip_params.json> <new_dir>'),
    'clearance': ('layout', 'clearance.py', '<trial.json> <result.json>'),
    'audit': ('review', 'audit.py', '<cold.dxf> <result.json> [--check <spec.json>]'),
}


def route(j):
    if not isinstance(j, dict) or 'goal' not in j:
        raise ValueError('Task object is missing required field: goal')
    flags = (
        'base_identified',
        'draft',
        'uses_checked',
        'model',
        'relations_checked',
        'design_choice',
        'resolved',
        'plan_ready',
    )
    for key in flags:
        if key in j and type(j[key]) is not bool:
            raise ValueError(f'{key} must be a JSON boolean (true or false)')
    goal = j['goal']
    if goal not in ('intake', 'plan', 'revise', 'sheet', 'review', 'model', 'style', 'replay'):
        raise ValueError('unknown goal')
    if goal == 'review':
        return ['commercial-cad-review']
    if goal == 'replay':
        return ['commercial-cad-plan']
    if goal == 'style':
        return ['commercial-design-planning']
    if goal == 'model':
        return ['commercial-cad-translation']
    if goal == 'intake' or not j.get('base_identified'):
        return ['commercial-project-intake']
    if j.get('draft') and not j.get('uses_checked'):
        return ['commercial-cad-room-use']
    if j.get('model') and not j.get('relations_checked'):
        return ['commercial-cad-translation']
    if j.get('design_choice') and not j.get('resolved'):
        return ['commercial-cad-options']
    if goal == 'sheet' and j.get('plan_ready'):
        return ['commercial-construction-detailing', 'commercial-cad-review']
    if goal == 'sheet':
        return ['commercial-cad-plan']
    return ['commercial-cad-layout']


if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        print('route <task.json>')
        for k, v in TOOLS.items():
            print(k, v[2])
        sys.exit(0)
    cmd = sys.argv.pop(1)
    if cmd not in TOOLS and cmd != 'route':
        raise SystemExit('Unsupported command; run with --help to see usage')
    args = sys.argv[1:]
    usage = cmd + ' ' + ('<task.json>' if cmd == 'route' else TOOLS[cmd][2])
    if args in (['-h'], ['--help']):
        print(usage)
        sys.exit(0)

    def positional(a):
        return all(x.strip() and not x.startswith('-') for x in a)

    if cmd == 'route':
        if len(args) != 1 or not positional(args):
            raise SystemExit(usage)
        try:
            print(*route(json.loads(Path(args[0]).read_text('utf-8-sig'))))
        except (ValueError, OSError) as exc:
            raise SystemExit('Task not routed: ' + str(exc))
        sys.exit(0)

    tag, name, _ = TOOLS[cmd]
    if cmd == 'resume':
        if len(args) not in (1, 3) or not positional(args[:1]) or (
            len(args) == 3 and (args[1] != '--entries' or not positional(args[2:]))
        ):
            raise SystemExit(usage)
    elif cmd in ('audit', 'options'):
        # Let argparse parse choices, but never mistake a help switch for a positional file.
        if len(args) < 2 or any(x in ('-h', '--help') for x in args):
            raise SystemExit(usage)
    else:
        sizes = {'new-run': (1,), 'labels': (2, 3), 'uses': (3,)}.get(cmd, (2,))
        if len(args) not in sizes or not positional(args):
            raise SystemExit(usage)

    # Optional extra dependency root; ordinary Python installations use installed ezdxf, shapely, pypdf, pypdfium2.
    base = Path(os.environ.get('CAD_PLAN_DEPS', '.'))
    for folder in [base / 'cad-intake/vendor', base / 'model-first-v2/mesh-vendor']:
        if folder.is_dir():
            sys.path.insert(0, str(folder))
    script = root / ('commercial-cad-' + tag) / 'scripts' / name
    sys.argv[0] = str(script)
    runpy.run_path(str(script), run_name='__main__')
