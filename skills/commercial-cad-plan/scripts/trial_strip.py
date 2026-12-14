"""Propose a run of rooms inside an orthogonal strip bounded by a registered DXF.
This is a local planning tool, not a site-wide solver. Assumes open space on the strip's front.
"""
import hashlib
import json
import math
import sys
from pathlib import Path

import ezdxf
from ezdxf import bbox
from ezdxf.lldxf.tagwriter import TagCollector


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def hashfile(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def tags(e):
    return [
        (t.code, round(t.value, 5) if isinstance(t.value, float) else t.value)
        for t in TagCollector.dxftags(e)
        if t.code not in (5, 105, 330, 331, 340, 360) and not (t.code in (43, 280) and t.value == 0)
    ]


def generate(job, out):
    need(not out.exists(), 'Use a new, separate output directory')
    raw = json.loads(job.read_text('utf-8-sig'))
    basis = raw['site']
    p = raw['proposal']
    src = job.parent / basis['file']
    need(basis['source'] in ('property_original_cad', 'unconfirmed_cad_extract'), 'Draft or 3D model cannot serve as base plan')
    need(basis.get('origin_record') and hashfile(src) == basis['sha256'], 'Base plan is unregistered or modified')
    if basis['source'] == 'property_original_cad':
        need(basis.get('confirmed_by') and basis.get('revision'), 'Property original CAD requires confirmed_by and revision')
    d = ezdxf.readfile(src)
    m = d.modelspace()
    need(d.header['$INSUNITS'] == 4, 'Verify drawing units first; tool requires millimeters ($INSUNITS == 4)')
    original = {e.dxf.handle: tags(e) for e in m}

    def entity(h):
        need(h in original, 'Anchor entity is not in model space: ' + h)
        return d.entitydb[h]

    limits = []
    for h in basis['back_edges']:
        e = entity(h)
        need(e.dxftype() == 'LINE', 'Current tool requires LINE back edges')
        limits.extend([e.dxf.start, e.dxf.end])
    lo = min(v.x for v in limits)
    hi = max(v.x for v in limits)
    y = limits[0].y
    need(max(abs(v.y - y) for v in limits) < .05, 'Selected back edges are not collinear')
    n = p['count']
    t = p['wall']
    depth = p['depth']
    door = p['door']
    sign = p['towards_y']
    rem = p['return']
    need(isinstance(n, int) and 1 <= n <= 60 and sign in [-1, 1] and min(t, door, depth, rem) > 0, 'Review strip proposal parameters')
    need(depth > door and p['min_inside'] > door + rem + t, 'Door width does not match minimum inside room template')
    contacts = set(basis.get('column_contacts', []))
    need(contacts.issubset(set(basis['avoid'])), 'Flush-contact columns must be listed in avoid obstacles')
    avoid = []
    for h in basis['avoid']:
        e = entity(h)
        if e.dxftype() == 'HATCH' and all(hasattr(q, 'vertices') for q in e.paths):
            for q in e.paths:
                xx = [v[0] for v in q.vertices]
                yy = [v[1] for v in q.vertices]
                if h in contacts:
                    need(
                        len(xx) == 4
                        and len(set(round(i, 3) for i in xx)) == len(set(round(i, 3) for i in yy)) == 2
                        and all(abs(v[2]) < 1e-7 for v in q.vertices),
                        'Only rectangular column hatches support automatic flush snapping',
                    )
                avoid.append((min(xx), min(yy), max(xx), max(yy), h))
        else:
            need(h not in contacts, 'Specify verified rectangular column hatch for flush contact')
            b = bbox.extents([e], fast=True)
            need(b.has_data, 'Unable to read obstacle extents: ' + h)
            avoid.append((b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y, h))

    def clear(x, X, a, b):
        return not any(min(X, x2) - max(x, x1) > .01 and min(max(a, b), y2) - max(min(a, b), y1) > .01 for x1, y1, x2, y2, h in avoid)

    snaps = {}
    for x1, y1, x2, y2, h in avoid:
        low, high = sorted(((y1 - y) * sign, (y2 - y) * sign))
        if h in contacts and low <= .01 and .01 < high < depth - .01 and x2 - x1 >= t:
            for u in (x1, x2 - t):
                if lo < u < hi - t:
                    snaps[u] = (high, h)

    def ok(x):
        offset = snaps.get(x, (0, ''))[0]
        return clear(x, x + t, y + sign * offset, y + sign * (depth + t))

    need(ok(lo) and ok(hi - t), 'End wall collides with column or window; re-select end anchors')
    need(clear(lo, hi, y + sign * depth, y + sign * (depth + t)), 'Corridor-facing wall intersects registered obstacle; adjust depth')
    weights = p.get('weights', [1] * n)
    need(len(weights) == n and min(weights) > 0, 'Room count does not match weights length')
    ideal = [lo + (hi - lo - t) * sum(weights[:i]) / sum(weights) for i in range(n + 1)]
    # Optimise neighbours jointly rather than accepting the first opening that fits.
    states = {lo: (0, [lo])}
    for i in range(1, n + 1):
        q = ideal[i]
        candidates = [hi - t] if i == n else [q + j * p['step'] for j in range(-p['steps_each_way'], p['steps_each_way'] + 1)]
        if i < n:
            candidates += [x for x in snaps if abs(x - q) <= p['step'] * p['steps_each_way']]
        nxt = {}
        for x in candidates:
            if not lo < x <= hi - t or not ok(x):
                continue
            for a, (cost, seq) in states.items():
                if x - a - t < p['min_inside']:
                    continue
                if not clear(a + t + rem, a + t + rem + door, y + sign * (depth - door), y + sign * depth):
                    continue
                bonus = p.get('contact_preference_mm', 0) ** 2 if x in snaps else 0
                total = cost + (x - q) ** 2 + (x - a - (ideal[i] - ideal[i - 1])) ** 2 - bonus
                if x not in nxt or total < nxt[x][0]:
                    nxt[x] = (total, seq + [x])
        need(nxt, 'No feasible strip layout under current constraints. Keep base plan and adjust weights, count, depth, or local geometry')
        states = nxt

    axes = states[hi - t][1]
    for layer, color in [('TRIAL-PART', 7), ('TRIAL-DOOR', 3), ('TRIAL-ID', 5)]:
        d.layers.new(layer, dxfattribs={'color': color})

    def rect(x, X, v, V):
        m.add_lwpolyline([(x, y + v * sign), (X, y + v * sign), (X, y + V * sign), (x, y + V * sign)], close=True, dxfattribs={'layer': 'TRIAL-PART'})

    for x in axes:
        rect(x, x + t, snaps.get(x, (0, ''))[0], depth + t)
    modules = []
    for i, (x, X) in enumerate(zip(axes, axes[1:]), 1):
        a = x + t + rem
        b = a + door
        Y = y + sign * depth
        rect(x + t, a, depth, depth + t)
        rect(b, X, depth, depth + t)
        m.add_line((a, Y), (a, Y - sign * door), dxfattribs={'layer': 'TRIAL-DOOR'})
        m.add_arc((a, Y), door, 270 if sign == 1 else 0, 360 if sign == 1 else 90, dxfattribs={'layer': 'TRIAL-DOOR'})
        m.add_mtext(
            f'R{i:02d}  /  {X - x - t:.0f}',
            dxfattribs={'char_height': min(130, (X - x - t) * .07), 'attachment_point': 5, 'insert': ((x + t + X) / 2, y + sign * depth * .38), 'layer': 'TRIAL-ID'},
        )
        modules.append(dict(room=i, inside_mm=round(X - x - t, 3), door_x=[a, b], partition_right_x=X, column_face=snaps.get(X, (0, None))[1]))

    out.mkdir(parents=True)
    f = out / 'trial.dxf'
    d.saveas(f)
    cold = ezdxf.readfile(f)
    need(all(h in cold.entitydb and tags(cold.entitydb[h]) == v for h, v in original.items()), 'Base plan entity round-trip mismatch')
    need(len(cold.modelspace().query('ARC[layer=="TRIAL-DOOR"]')) == n, 'Door swing arc count mismatch on reload')
    need(abs(sum(r['inside_mm'] for r in modules) + (n + 1) * t - (hi - lo)) < .001 * n, 'Strip dimension chain failed to close')
    report = dict(
        status='PARTIAL_TRIAL_ONLY',
        shell_objects=len(original),
        anchor_span_mm=hi - lo,
        rooms=modules,
        front_y=y + sign * (depth + t),
        unverified=[
            'Whether all remaining entities in the zone are registered',
            'Adjacent spaces, daylighting, usable clearances, and full business circulation',
            'Other floors and specialist engineering disciplines',
        ],
    )
    (out / 'trial.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print('trial', len(modules), [q['inside_mm'] for q in modules])


if __name__ == '__main__':
    generate(Path(sys.argv[1]), Path(sys.argv[2]))
