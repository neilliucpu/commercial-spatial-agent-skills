"""Compile traceable room relations onto a separately pinned CAD layout. No executable input."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path


def req(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(f):
    return json.loads(f.read_text('utf-8-sig'))


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def save(f, x):
    f.write_text(json.dumps(x, ensure_ascii=False, indent=2), 'utf8')


def index(records):
    d = {r['id']: r for r in records}
    req(len(d) == len(records) and all(isinstance(k, str) and k.strip() for k in d), 'Empty or duplicate room ID')
    return d


def fronts(p, cards, profile, out, hold):
    """Free-standing millimetre overlay. Only orthogonal approved door + fixed pane prototypes."""
    import ezdxf
    from shapely.geometry import LineString, Point, box
    from shapely.ops import unary_union

    d = ezdxf.new('R2010')
    d.units = 4
    d.appids.new('CADPLAN')
    for layer, col in [('REF-JAMB', 4), ('REF-GLASS', 5), ('REF-OPEN', 2)]:
        d.layers.new(layer, dxfattribs={'color': col})
    m = d.modelspace()
    t, a, w = p['wall'], p['return_mm'], p['opening']
    j, end, g = profile['frame'], profile['end'], profile['glass']
    req(
        profile['basis'].strip() and min(t, w, j, end, g) > 0 and a >= 0 and g < t and 'columns' in p and 'stops' in p,
        'Requires design profile, obstacle lists, and positive dimensions',
    )
    obs = unary_union([box(*b) for b in list(p['columns'].values()) + p['stops']])
    for c in cards:
        k = c['id']
        if c['relations'].get('front', {}).get('value') != 'door_fixed_glass' or not c['front_host']:
            continue
        (x, y), q = c['front_host']
        L = math.dist((x, y), q)
        u, v = (q[0] - x) / L, (q[1] - y) / L
        dx, dy = {'N': (0, 1), 'S': (0, -1), 'E': (1, 0), 'W': (-1, 0)}[c['entry']]

        def P(s, z):
            return [x + u * s + dx * z, y + v * s + dy * z]

        cut = LineString([P(0, t / 2), P(L, t / 2)]).intersection(obs)
        if not cut.is_empty:
            if cut.distance(Point(P(L, t / 2))) > .01 or cut.geom_type != 'LineString':
                hold.append(k + ' mid-span obstacle requires manual segmentation')
                continue
            L -= cut.length
        if L <= a + w + 2 * j + end or box(*P(a, 0), *P(L, t)).intersection(obs).area > .1:
            hold.append(k + ' door-glazing assembly clashes with column or window; re-select edge or adjust opening')
            continue
        glass = [[P(a + w + j, z), P(L - end - j, z)] for z in ((t - g) / 2, (t + g) / 2)]
        c['glass'] = glass

        def tag(e):
            e.set_xdata('CADPLAN', [(1000, k)])

        for pt1, pt2 in glass:
            tag(m.add_line(pt1, pt2, dxfattribs={'layer': 'REF-GLASS'}))
        for st in (a + w, L - end - j):
            tag(m.add_lwpolyline([P(st, 0), P(st + j, 0), P(st + j, t), P(st, t)], close=True, dxfattribs={'layer': 'REF-JAMB'}))
        for st in (a, a + w):
            tag(m.add_line(P(st, 0), P(st, t), dxfattribs={'layer': 'REF-OPEN'}))
    if len(m):
        d.saveas(out / 'fronts.dxf')


def compile_plan(path, out):
    config = read(path)

    def pin(item):
        p = (path.parent / item['file']).resolve()
        req(p.is_file() and sha(p) == item['sha256'], 'File missing or modified: ' + str(p))
        return p

    a = config['base']
    base = pin(a)
    req(
        a['source'] in ('property_original_cad', 'unconfirmed_cad_extract')
        and a['unit'] == 'mm'
        and a['origin'].strip()
        and base.suffix.lower() in ('.dwg', '.dxf'),
        'Base must be registered property CAD or extracted shell',
    )
    if base.suffix.lower() == '.dxf':
        import ezdxf

        req(ezdxf.readfile(base).header.get('$INSUNITS') == 4, 'Base plan units are not millimeters ($INSUNITS != 4)')
    plan = pin(config['plan'])
    p = read(plan)
    use = read(pin(config['uses']))
    req(config['plan']['source'] == 'cad_design' and p['shell_sha256'] == a['sha256'], 'Design plan must bind to same base CAD hash')
    req(use['draft_sha256'] == config['draft_sha256'] and len(use['draft_sha256']) == 64, 'Uses file does not match draft SHA-256')
    rooms = index(p['rooms'])
    uses = index(use['rooms'])
    scope = config['rooms']
    req(rooms and len(scope) == len(rooms) and set(scope) == set(rooms) == set(uses), 'Scope, uses, and design room IDs mismatch')
    req(config['revision'].strip(), 'Missing revision')

    hold = []
    ignored = []
    accepted = defaultdict(dict)
    facts = defaultdict(list)
    rank = {'draft': 1, 'model': 2, 'user': 3}
    choices = {
        'front': {'door_fixed_glass', 'solid_door', 'open', 'sliding', 'double'},
        'faces': set('NSEW'),
        'privacy': {'transparent', 'opaque', 'partial'},
        'sequence': {'linear', 'loop', 'island', 'branch'},
    }
    for source in config.get('references', []):
        kind = source['kind']
        req(kind in rank, 'Unknown reference kind')
        try:
            observations = read(pin(source))
        except (OSError, ValueError):
            if kind != 'model':
                raise
            hold.append('Model file missing or cache modified; ignoring this batch of model relations')
            continue
        for v in observations:
            k = v['id']
            field = v['field']
            val = v.get('value')
            ref = v.get('witness')
            ok = (field in choices and isinstance(val, str) and val in choices[field]) or (
                field in ('near', 'connects') and isinstance(val, str) and val in rooms and val != k
            )
            if k not in rooms or v.get('usable') is not True or not ok or not isinstance(ref, str) or not ref.strip():
                ignored.append([k, kind, field, 'Out of scope, unverified evidence, or disallowed field'])
                continue
            facts[k, field].append((rank[kind], val, kind, ref))

    for (k, field), items in facts.items():
        top = max(a[0] for a in items)
        best = [x for x in items if x[0] == top]
        if len(set(x[1] for x in best)) > 1:
            hold.append(k + ' ' + field + ' same-priority conflict; keeping CAD trial')
            continue
        _, value, source, ref = best[0]
        accepted[k][field] = {'value': value, 'source': source, 'witness': ref}
        for weight, v, origin, why in items:
            if weight < top and value != v:
                ignored.append([k, origin, field, 'Selected ' + source, why])

    cards = []
    changed = []
    for k, r in rooms.items():
        u = uses[k]
        name = u['use']
        if u['source'] not in ('user', 'draft_text', 'draft_record') or not name:
            name = None
            hold.append(k + ' lacks traceable use evidence; retaining CAD trial without sign-off')
        elif not (u.get('records') or u.get('user_record') or u.get('draft_record')):
            raise ValueError(k + ' room use lacks source evidence')
        x, y, X, Y = r['box']
        req(all(math.isfinite(z) for z in r['box']) and x < X and y < Y, k + ' invalid design bounding box')
        side = r.get('entry')
        req(side in ('N', 'S', 'E', 'W', None), k + ' invalid entry side')
        face = {'N': [[x, Y], [X, Y]], 'S': [[X, y], [x, y]], 'W': [[x, y], [x, Y]], 'E': [[X, y], [X, Y]], None: None}[side]
        if name in ('storage', 'storeroom', 'utility', 'warehouse'):
            if r.get('seats') or r.get('use') != 'storage':
                changed.append(k)
            r.update(use='storage', seats=0)
        elif name and r.get('use') == 'storage':
            raise ValueError(k + ' existing storage use conflicts with uses table; re-lay out room')
        rel = accepted[k]
        if rel.get('front') and not face:
            hold.append(k + ' requires entry side specified in CAD')
        r.update(design_use=name, relations=rel)
        cards.append(dict(
            id=k,
            use=name,
            source=u['source'],
            evidence=u.get('user_record') or u.get('records') or u.get('draft_record'),
            box=r['box'],
            front_host=face,
            relations=rel,
            entry=side,
            seats=r.get('seats'),
        ))

    p['shell'] = str(base)
    # No source model numeric payload, including cached instances, is forwarded.
    p['mesh'] = None
    p.pop('mesh_sha256', None)
    for r in rooms.values():
        r.pop('model_frame', None)
    p['design_revision'] = config['revision']
    res = dict(
        revision=config['revision'],
        base_sha256=sha(base),
        base_confirmed=bool(a['source'] == 'property_original_cad' and a.get('confirmed_by') and a.get('revision')),
        plan_sha256=sha(plan),
        draft_sha256=use['draft_sha256'],
        input_hash=sha(path),
        cards=cards,
        ignored=ignored,
        holds=hold,
        storage_reset=changed,
        release=False,
    )
    out.mkdir(parents=True, exist_ok=False)
    if 'front_profile' in config:
        fronts(p, cards, config['front_profile'], out, hold)
    save(out / 'design.json', p)
    res['design_sha256'] = sha(out / 'design.json')
    save(out / 'intent.json', res)
    return res


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('job', type=Path)
    ap.add_argument('out', type=Path)
    a = ap.parse_args()
    j = compile_plan(a.job, a.out)
    print('trial_only', 'rooms', len(j['cards']), 'holds', len(j['holds']), 'ignored', len(j['ignored']))
