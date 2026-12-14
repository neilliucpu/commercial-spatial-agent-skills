"""Cross-check a dimensioned set against a pre-plot scope. Read-only. Never approves design."""
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import sys

import ezdxf
import pypdfium2 as pdfium


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def require(x, s):
    if not x:
        raise ValueError(s)


def compact(x):
    return ''.join(x.split())


def xy(v):
    return tuple(v)[:2]


def same(a, b, tol=.02):
    return math.dist(xy(a), xy(b)) <= tol


def visible(e, d, v=None):
    if not e.is_alive or e.dxf.get('invisible', 0):
        return False
    layer = d.layers.get(e.dxf.layer)
    return not (layer.is_off() or layer.is_frozen() or not layer.dxf.plot or (v and v.is_frozen(e.dxf.layer)))


def actual_views(layout, paper):
    # A cold save may reset both special and plotted viewport IDs to 0.
    raw = list(layout.query('VIEWPORT'))

    def system(e):
        v = e.dxf
        if v.flags & 16384:
            return False
        if v.id == 1:
            return True
        return (
            v.id == 0
            and v.status == 0
            and v.layer.casefold() in ('0', 'viewports')
            and abs(v.width - paper[0] * 1.1) < .02
            and abs(v.height - paper[1] * 1.1) < .02
            and abs(v.view_height - v.height) < .02
            and same(v.center, v.view_center_point)
        )

    special = [e for e in raw if system(e)]
    return [e for e in raw if e not in special] if len(special) == 1 else raw


def check_slots(q, d, tp, s, slots, sizes, minimum, check):
    """Paper-space rows with upper-left MTEXT anchors. Coordinates in paper mm."""
    n = s['name']
    rows = s['required_text']
    zones = []
    found = []
    require(isinstance(slots, list) and len(slots) == len(rows) > 0, n + ' note_slots count mismatches required_text')
    entities = [e for e in q.query('MTEXT TEXT') if visible(e, d)]
    for j, (slot, want) in enumerate(zip(slots, rows), 1):
        key = n + '/' + str(j)
        require(len(slot) == 4 and all(type(i) in (float, int) and math.isfinite(i) for i in slot), key + ' invalid note_slot box')
        x, y, h, width = slot
        l, b, r, t = x - 3, y - h - 2.4, x + width, y + 1.5
        require(h >= minimum and width > 0 and l >= 0 and b >= 0 and r <= sizes[0] and t <= sizes[1], key + ' note_slot out of paper bounds or below min height')
        require(all(l >= rr or r <= ll or b >= tt or t <= bb for ll, bb, rr, tt in zones), key + ' note_slot boxes overlap')
        zones.append((l, b, r, t))
        matches = [e for e in entities if l <= e.dxf.insert.x < r and b <= e.dxf.insert.y < t]
        ok = False
        handle = None
        if len(matches) == 1 and matches[0].dxftype() == 'MTEXT':
            e = matches[0]
            z = e.dxf
            handle = z.handle
            ok = (
                same(z.insert, (x, y))
                and z.attachment_point == 1
                and abs(z.char_height - h) < .001
                and abs(e.get_rotation()) < .001
                and tuple(z.extrusion) == (0, 0, 1)
                and compact(e.text) == compact(e.plain_text()) == compact(want)
            )
        check(ok, key, 'Note line text, anchor, height, or entity count mismatch')
        printed = tp.get_text_bounded(*[p * 72 / 25.4 for p in (l, b, r, t)])
        exact = compact(printed) == compact(want)
        check(exact, key, 'Plotted PDF note line shifted, missing, or altered')
        found.append(dict(row=j, handle=handle, slot=slot, cad=ok, pdf=exact))
    return found


def ticks_ok(block, d, vp, z, axis):
    """Single unbroken dimension line with two extension lines and oblique tick inserts."""
    k = int(axis == 90)
    u = 1 - k
    pos = z.defpoint[u]
    at = sorted((z.defpoint2[k], z.defpoint3[k]))
    lines = [e for e in block.query('LINE') if visible(e, d, vp)]
    arrows = [e for e in block.query('INSERT') if visible(e, d, vp)]
    if len(lines) != 3 or len(arrows) != 2:
        return False

    def near(a, b):
        return abs(a - b) < .02

    def extends(e, location):
        a = e.dxf.start
        b = e.dxf.end
        return (
            near(a[k], location)
            and near(b[k], location)
            and abs(a[u] - b[u]) > .02
            and min(a[u], b[u]) - .02 <= pos <= max(a[u], b[u]) + .02
        )

    if not all(any(extends(e, x) for e in lines) for x in at):
        return False
    if not any(
        near(e.dxf.start[u], pos) and near(e.dxf.end[u], pos) and same(sorted([e.dxf.start[k], e.dxf.end[k]]), at)
        for e in lines
    ):
        return False
    for e, x in zip(sorted(arrows, key=lambda a: a.dxf.insert[k]), at):
        p = e.dxf.insert
        if not (near(p[k], x) and near(p[u], pos) and e.dxf.name.upper() == '_OBLIQUE'):
            return False
        strokes = list(e.virtual_entities())
        if len(strokes) != 1 or strokes[0].dxftype() != 'LINE' or not visible(strokes[0], d, vp):
            return False
        line = strokes[0].dxf
        if min(abs(line.end[i] - line.start[i]) for i in (0, 1)) < .02:
            return False
    return True


def ink_boxes(tp, text):
    # A PDF extractor may put digits on adjacent baselines in a single string.
    require(len(text) == tp.count_chars(), 'PDF text length mismatches char count; inspect character by character')
    return {i: tuple(t * 25.4 / 72 for t in tp.get_charbox(i)) for i, ch in enumerate(text) if not ch.isspace()}


def numeric_runs(tp, text, boxes):
    candidates = defaultdict(list)
    for hit in re.finditer(r'(?<![0-9.])[0-9]+(?:[.][0-9]+)?(?![0-9.])', text):
        start = hit.start()
        for i in range(start + 1, hit.end() + 1):
            split = i == hit.end()
            if not split:
                a, b = boxes[i - 1], boxes[i]
                angle = pdfium.raw.FPDFText_GetCharAngle(tp.raw, i)
                # A generous gap in the direction normal to the baseline.
                # Never split on a decimal point or on a gap within the same baseline.
                j = int(abs(math.sin(angle)) < .5)
                gap = max(a[j], b[j]) - min(a[j + 2], b[j + 2])
                split = (
                    text[i - 1].isdigit()
                    and text[i].isdigit()
                    and abs(math.sin(2 * angle)) < .002
                    and gap > max(.7, .4 * max(a[j + 2] - a[j], b[j + 2] - b[j]))
                )
            if split:
                group = [boxes[t] for t in range(start, i)]
                bounds = [fn(p[j] for p in group) for j, fn in enumerate((min, min, max, max))]
                candidates[text[start:i]].append((start, bounds))
                start = i
    return candidates


def clashes(boxes, text, q, d, frame):
    """Clear overlapping glyphs and long paper-space column rules. Not a linework proof."""
    out = []
    window = []
    rules = [
        (xy(e.dxf.start), xy(e.dxf.end))
        for e in q.query('LINE')
        if visible(e, d) and math.dist(xy(e.dxf.start), xy(e.dxf.end)) > 26
    ]
    for i, (x, y, r, t) in sorted(boxes.items(), key=lambda e: e[1][0]):
        if r - x < .1 or t - y < .1:
            continue
        window = [(k, b) for k, b in window if b[2] > x + .24]
        for k, (x0, y0, r0, t0) in window:
            dx = min(r, r0) - max(x, x0)
            dy = min(t, t0) - max(y, y0)
            if min(dx, dy) > .38 and dx * dy > .42 * min((r - x) * (t - y), (r0 - x0) * (t0 - y0)):
                out.append(['text_overlap', text[k], text[i], round(x, 2), round(y, 2)])
        window.append((i, (x, y, r, t)))
        if frame and (x < frame[0] - .05 or y < frame[1] - .05 or r > frame[2] + .05 or t > frame[3] + .05):
            out.append(['glyph_outside_frame', text[i], round(x, 2), round(y, 2)])
        for (a, b), (c, f) in rules:
            if (
                (abs(a - c) < .01 and x + .35 < a < r - .35 and min(b, f) < y and max(b, f) > t)
                or (abs(b - f) < .01 and y + .35 < b < t - .35 and min(a, c) < x and max(a, c) > r)
            ):
                out.append(['glyph_crosses_rule', text[i], round(x, 2), round(y, 2)])
        if len(out) >= 24:
            break
    return out


def view_map(sheet, viewports, req, check):
    n = sheet['name']
    specs = sheet.get('viewports')
    if specs is None:
        specs = [dict(sheet, id='')] if sheet['scale'] else []
        require(all(not z.get('viewport') for z in req), n + ' single-viewport conflict with span viewport field')
    else:
        require(
            'scale' not in sheet
            and isinstance(specs, list)
            and len(specs) > 1
            and all(
                isinstance(v.get('id'), str)
                and v['id'].strip()
                and v['scale'] > 0
                and len(v['pos']) == len(v['size']) == len(v['center']) == 2
                and min(v['size']) > 0
                for v in specs
            )
            and len({v['id'] for v in specs}) == len(specs),
            n + ' invalid multi-viewport spec',
        )
        require(all(z.get('viewport') in {v['id'] for v in specs} for z in req), n + ' span missing valid viewport binding')
    check(len(viewports) == len(specs), n, 'Viewport count mismatch')
    if len(viewports) != len(specs):
        return {}
    mapping = {}
    taken = set()
    for cfg in specs:
        matches = [v for v in viewports if v.dxf.handle not in taken and (len(specs) == 1 or same(cfg['pos'], v.dxf.center))]
        if len(matches) != 1:
            check(False, n, 'Viewport position mismatch or ambiguous match')
            continue
        vp = matches[0]
        taken.add(vp.dxf.handle)
        sc = cfg['scale']
        w = vp.dxf.width
        h = vp.dxf.height
        cx, cy = xy(vp.dxf.center)
        check(
            h > 0
            and w > 0
            and abs(vp.dxf.view_height / h - sc) < .0001
            and vp.dxf.flags & 16384
            and not vp.dxf.flags & (1 + 65536 + 131072)
            and abs(vp.dxf.view_twist_angle) < 1e-6
            and tuple(vp.dxf.view_direction_vector) == (0, 0, 1)
            and same(vp.dxf.view_target_point, (0, 0)),
            n,
            'Unsupported viewport scale, lock, or orientation',
        )
        mx, my = xy(vp.dxf.view_center_point)
        check(same([mx, my], cfg['center']), n, 'Viewport view center shifted')
        if 'size' in cfg:
            check(same(cfg['size'], [w, h]) and same(cfg['pos'], [cx, cy]), n, 'Viewport paper size or position shifted')
        if 'frozen_layers' in cfg:
            check(set(cfg['frozen_layers']) == set(vp.frozen_layers), n, 'Viewport frozen_layers mismatch')
        bounds = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        for _, _, _, (l, b, r, t) in mapping.values():
            check(min(r, bounds[2]) - max(l, bounds[0]) < .01 or min(t, bounds[3]) - max(b, bounds[1]) < .01, n, 'Overlapping viewports must be verified separately')

        def project(p, cx=cx, cy=cy, mx=mx, my=my, sc=sc):
            return (cx + (p[0] - mx) / sc, cy + (p[1] - my) / sc)

        mapping[cfg['id']] = (vp, sc, project, bounds)
    return mapping


def load_inputs(job):
    task = read(job)
    files = {}
    for key in ('scope', 'drawing', 'pdf'):
        t = task[key]
        p = (job.parent / t['file']).resolve()
        require(p.is_file() and t['sha256'] == digest(p), 'Input missing or modified: ' + key)
        files[key] = p
    scope = read(files['scope'])
    require(task['revision'] and scope['revision'] == task['revision'] and scope['basis'].strip(), 'Missing or mismatched revision/basis')
    return task, scope, ezdxf.readfile(files['drawing']), pdfium.PdfDocument(str(files['pdf']))


def run(task, scope, d, book):
    sheets = scope['sheets']
    spans = scope['spans']
    names = [z['name'] for z in sheets]
    require(names and all(names) and len(names) == len(set(names)), 'Empty or duplicate sheet names')
    require(len(spans) == scope['dimensions'] > 0 and len(spans) == len(set(z['id'] for z in spans)), 'Span count or ID mismatch')
    require(all(z['sheet'] in names and z['id'] and z['angle'] in (0, 90) and z['mm'] > 0 and math.isfinite(z['mm']) for z in spans), 'Invalid span registration')
    sizes = scope['paper_mm']
    tag = scope['appid']
    minh = scope['min_mm']
    require(0 < minh <= 20 and 0 < len(tag) <= 31 and len(sizes) == 2 and min(sizes) > 0, 'Invalid paper_mm or min_mm')
    mode = scope.get('dim_graphics')
    require(mode in (None, 'ticks'), 'Unsupported dim_graphics mode')
    failures = []
    rows = []
    pg_rows = []

    def check(ok, loc, why):
        if not ok:
            failures.append([loc, why])

    check(minh >= 2.5, '*', 'Nominal dimension text height floor must be >= 2.5 mm')
    minh = max(2.5, minh)
    check(d.header.get('$INSUNITS') == 4, '*', 'Drawing units are not mm ($INSUNITS != 4)')
    check([k for k in d.layouts.names_in_taborder() if k != 'Model'] == names, '*', 'Layout list or tab order mismatch')
    check(len(book) == len(names), '*', 'PDF page count mismatch')
    ents = defaultdict(list)
    for e in d.modelspace().query('DIMENSION'):
        k = next((p.value for p in e.get_xdata(tag) if p.code == 1000), None) if e.has_xdata(tag) else None
        ents[k].append(e)
    check(set(ents) == set(z['id'] for z in spans) and all(len(x) == 1 for x in ents.values()), '*', 'Missing, extra, duplicate, or untagged XDATA dimensions')
    for idx, s in enumerate(sheets):
        n = s['name']
        sc = s.get('scale', 1)
        req = [v for v in spans if v['sheet'] == n]
        require(isinstance(s['required_text'], list) and s['title'] and sc >= 0 and len(req) == s['dimensions'] and (sc > 0 or not req), n + ' sheet dimension count mismatch')
        require(s['required_text'] or (isinstance(s.get('note_na'), str) and s['note_na'].strip()), n + ' empty required_text without note_na explanation')
        if n not in d.layouts or idx >= len(book):
            check(False, n, 'Missing layout or PDF page')
            continue
        q = d.layouts.get(n)
        pg = book[idx]
        tp = pg.get_textpage()
        text = tp.get_text_range(0, tp.count_chars()) if tp.count_chars() else ''
        check(same([v * 25.4 / 72 for v in pg.get_size()], sizes, .6), n, 'PDF paper size mismatch')
        cad = [compact(e.plain_text()) for e in q.query('MTEXT TEXT') if visible(e, d)]
        printable = compact(text)
        for piece in [n, s['title']] + s['required_text']:
            k = compact(piece)
            require(k, n + ' empty check string')
            check(any(k in c for c in cad), n, 'Missing text in CAD layout: ' + piece[:42])
            check(k in printable, n, 'Missing text in plotted PDF: ' + piece[:42])
        if 'margins' in scope:
            frames = [e for e in q.query('LWPOLYLINE') if e.dxf.layer == scope['frame_layer'] and e.closed and len(e) == 4 and visible(e, d)]
            L, B, R, T = scope['margins']
            u, v = sizes
            pts = [(L, B), (u - R, B), (u - R, v - T), (L, v - T)]
            check(
                len(frames) == 1
                and all(any(same(p, i) for i in frames[0].get_points('xy')) for p in pts)
                and abs(abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(list(frames[0]), list(frames[0])[1:] + list(frames[0])[:1]))) / 2 - (u - R - L) * (v - T - B)) < .1,
                n,
                'Frame geometry or binding margins mismatch',
            )
        vs = actual_views(q, sizes)
        check(not len(q.query('DIMENSION')), n, 'Unregistered paper-space DIMENSION present')
        slots = s.get('note_slots', scope.get('note_slots'))
        notes = check_slots(q, d, tp, s, slots, sizes, minh, check) if slots is not None else []
        mapping = view_map(s, vs, req, check)
        for label in q.query('MTEXT TEXT'):
            if not visible(label, d):
                continue
            h = label.dxf.char_height if label.dxftype() == 'MTEXT' else label.dxf.height
            check(h >= 2.5 - .001, n, 'Paper-space text nominal height < 2.5 mm: ' + label.dxf.handle)
        frame = (L, B, u - R, v - T) if 'margins' in scope else None
        boxes = ink_boxes(tp, text)
        overlap = clashes(boxes, text, q, d, frame)
        for issue in overlap:
            check(False, n, 'PDF glyph suspicion: ' + ' '.join(map(str, issue)))
        pg_rows.append(dict(sheet=n, required=len(req), text=len(s['required_text']), scale=s.get('scale'), checked_rows=notes, viewports=list(mapping), collisions=overlap))
        candidates = numeric_runs(tp, text, boxes)
        picked = []
        used = set()
        for z in req:
            k = z['id']
            before = len(failures)
            key = z.get('viewport', '')
            if key not in mapping:
                check(False, k, 'Viewport mismatch')
                continue
            vp, sc, to_page, bounds = mapping[key]
            if len(ents[k]) != 1:
                check(False, k, 'Expected exactly 1 CAD entity for span')
                continue
            e = ents[k][0]
            z0 = e.dxf
            check(z0.layer == z['layer'] and visible(e, d, vp), k, 'Wrong layer, frozen, hidden, or non-plot')
            check(
                z0.dimtype & 15 == 0
                and abs((z0.angle - z['angle'] + 90) % 180 - 90) < .001
                and abs(z0.oblique_angle) < .001
                and abs(z0.defpoint2.z) + abs(z0.defpoint3.z) < .001
                and tuple(z0.extrusion) == (0, 0, 1),
                k,
                'Non-orthogonal linear dimension or wrong orientation',
            )
            aa, bb = map(xy, [z0.defpoint2, z0.defpoint3])
            check(len(z['a']) == len(z['b']) == 2 and abs(abs(z['a'][int(z['angle'] == 90)] - z['b'][int(z['angle'] == 90)]) - z['mm']) < .02, k, 'Registered endpoints mismatch registered mm')
            check((same(aa, z['a']) and same(bb, z['b'])) or (same(aa, z['b']) and same(bb, z['a'])), k, 'Extension line origin mismatch')
            actual = abs(float(e.get_measurement()))
            check(abs(actual - z['mm']) < .02 and abs(e.override().get('dimlfac', 1) - 1) < 1e-8 and z0.text in ('', '<>'), k, 'Measured length, dimlfac, or text override mismatch')
            block = e.get_geometry_block()
            ts = list(block.query('MTEXT')) if block else []
            if len(ts) != 1:
                check(False, k, 'Missing unique native MTEXT in dimension block')
                continue
            if mode == 'ticks':
                check(ticks_ok(block, d, vp, z0, z['angle']), k, 'Incomplete, shifted, or non-plot dimension graphics')
            else:
                check(any(visible(x, d, vp) for x in block.query('LINE LWPOLYLINE POLYLINE')), k, 'No visible dimension linework')
            if mode == 'ticks':
                edges = list(block.query('LINE')) + [o for a in block.query('INSERT') for o in a.virtual_entities() if o.dxftype() == 'LINE']
                for line in edges:
                    for point in [line.dxf.start, line.dxf.end]:
                        px, py = to_page(point)
                        check(bounds[0] - .001 <= px <= bounds[2] + .001 and bounds[1] - .001 <= py <= bounds[3] + .001, k, 'Dimension linework or tick exceeds viewport bounds')
            mt = ts[0]
            s0 = mt.plain_text().strip()
            ht = mt.dxf.char_height / sc
            check(visible(mt, d, vp) and mt.text.strip() == s0 and ht >= minh - .001 and mt.dxf.attachment_point == 5, k, 'Native text height, anchor, or layer failure')
            places = e.override().get('dimdec', 0)
            check(bool(re.fullmatch(r'\d+(?:\.\d+)?', s0)) and abs(float(s0) - actual) <= .5 * (10 ** (-places)) + .0001, k, 'Displayed number or decimal precision mismatch')
            tx, ty = to_page(mt.dxf.insert)
            near = [(math.dist((tx, ty), ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)), ii, b) for ii, b in candidates[s0] if ii not in used]
            loc = None
            if near and min(near)[0] < 1.35:
                dist, ii, loc = min(near)
                used.add(ii)
                check(loc[0] >= bounds[0] and loc[1] >= bounds[1] and loc[2] <= bounds[2] and loc[3] <= bounds[3], k, 'Plotted PDF number exceeds viewport bounds')
                for p, b in picked:
                    check(not (min(loc[2], b[2]) - max(loc[0], b[0]) > .12 and min(loc[3], b[3]) - max(loc[1], b[1]) > .12), k, 'PDF number overlaps dimension ' + p)
                picked.append((k, loc))
            else:
                check(False, k, 'Matching number missing or clipped at projected PDF location')
            rows.append(dict(id=k, viewport=key, handle=z0.handle, mm=actual, shown=s0, height_mm=ht, projected=[tx, ty], printed_box=loc, ok=len(failures) == before))
    return dict(
        revision=task['revision'],
        dim_graphics=mode or 'basic',
        slot_pages=sum(bool(g['checked_rows']) for g in pg_rows),
        basis=scope['basis'],
        files={k: task[k]['sha256'] for k in ('scope', 'drawing', 'pdf')},
        ok=not failures,
        issues=failures,
        pages=pg_rows,
        dimensions=rows,
        limits='Verifies only listed sheets, margin notes, and orthogonal dimension transfer. Unslotted notes use substring matching. Tick/extension checks apply only in ticks mode on CAD entities, not full PDF linework; source independence, masking, physical clearances, and code applicability require separate verification.',
    )


def main():
    if len(sys.argv) != 3:
        raise SystemExit('depth <task.json> <new_result.json>')
    job, out = map(Path, sys.argv[1:])
    args = load_inputs(job)
    result = run(*args)
    with out.open('x', encoding='utf8') as f:
        json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=1)
    print(len(result['pages']), 'pages', len(result['dimensions']), 'dimensions', len(result['issues']), 'issues')
    if not result['ok']:
        print(result['issues'][:8])
        sys.exit(2)


if __name__ == '__main__':
    main()
