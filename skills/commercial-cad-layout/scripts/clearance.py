"""Test explicit 2D activity footprints and marked routes. No generic clearance thresholds."""
import json
import math
from pathlib import Path
import sys

from shapely.affinity import translate
from shapely.geometry import LineString, Polygon, box


def shape(v):
    if not v:
        raise ValueError('Missing geometry')
    if len(v) == 4 and isinstance(v[0], (int, float)):
        if not v[0] < v[2] or not v[1] < v[3]:
            raise ValueError('Invalid box coordinate order [xmin, ymin, xmax, ymax]')
        g = box(*v)
    else:
        g = Polygon(v)
    if g.is_empty or not g.is_valid or g.area <= 0:
        raise ValueError('Invalid or zero-area polygon/box')
    return g


def inspect(z):
    free = shape(z['boundary'])
    items = z.get('items', [])
    if not items and not z.get('routes'):
        raise ValueError('Zone has neither items nor routes')
    lines = []
    solids = {}
    sweeps = {}
    unresolved = []

    def flag(issue, a, b):
        lines.append([issue, a, b])

    for a in items:
        k = a['id']
        if not k or k in solids:
            raise ValueError('Empty or duplicate item ID')
        g = shape(a['shape'])
        solids[k] = g
        if a.get('role') != 'fixed' and not free.buffer(.001).covers(g):
            flag('out_of_bounds', k, 'boundary')
        if a.get('motion_unknown'):
            unresolved.append(k)
        if 'sweep' in a:
            sweeps[k] = shape(a['sweep']).union(g)
        elif 'move' in a:
            dx, dy = a['move']
            if not math.isfinite(dx + dy) or (dx == 0 and dy == 0):
                raise ValueError('Invalid move vector')
            sweeps[k] = g.union(translate(g, dx, dy)).convex_hull
        if k in sweeps and not free.buffer(.001).covers(sweeps[k]):
            flag('motion_out_of_bounds', k, 'boundary')

    for i, a in enumerate(items):
        k = a['id']
        for b in items[:i]:
            h = b['id']
            if a.get('role') == b.get('role') == 'fixed':
                continue
            if solids[k].intersection(solids[h]).area > .01:
                flag('static_overlap', h, k)
            if k in sweeps and sweeps[k].intersection(solids[h]).area > .01:
                flag('motion_collision', k, h)
            if h in sweeps and sweeps[h].intersection(solids[k]).area > .01:
                flag('motion_collision', h, k)
            if k in sweeps and h in sweeps and sweeps[k].intersection(sweeps[h]).area > .01:
                flag('concurrent_motion_conflict', h, k)

    ids = set()
    for route in z.get('routes', []):
        k = route['id']
        w = route.get('width')
        if not k or k in ids:
            raise ValueError('Missing or duplicate route ID')
        ids.add(k)
        if w is None:
            unresolved.append(k)
            continue
        path = LineString(route['points'])
        if not math.isfinite(w) or w <= 0 or path.length <= 0:
            raise ValueError('Invalid route trial width or zero-length path')
        strip = path.buffer(w / 2, cap_style='flat', join_style='round')
        if not free.buffer(.001).covers(strip):
            flag('route_out_of_bounds', k, 'boundary')
        for h, g in solids.items():
            if strip.intersection(g).area > .01:
                flag('route_blocked', k, h)
            elif h in sweeps and strip.intersection(sweeps[h]).area > .01:
                flag('motion_blocks_route', k, h)

    return dict(
        zone=z['id'],
        objects=len(items),
        motions=len(sweeps),
        routes=len(ids),
        issues=lines,
        unknown=unresolved,
        status='revise' if lines else 'incomplete' if unresolved else 'clear_in_test',
    )


def check(job):
    if job.get('unit') != 'mm' or not job.get('zones') or not job.get('basis'):
        raise ValueError('Requires unit="mm", non-empty zones, and non-empty basis')
    checked = [inspect(z) for z in job['zones']]
    if len({x['zone'] for x in checked}) != len(checked):
        raise ValueError('Duplicate zone ID')
    return dict(basis=job['basis'], release=False, zones=checked)


if __name__ == '__main__':
    report = check(json.loads(Path(sys.argv[1]).read_text('utf-8-sig')))
    with Path(sys.argv[2]).open('x', encoding='utf8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    issues = [r['zone'] for r in report['zones'] if r['status'] != 'clear_in_test']
    print('review', issues)
    sys.exit(2 if issues else 0)
