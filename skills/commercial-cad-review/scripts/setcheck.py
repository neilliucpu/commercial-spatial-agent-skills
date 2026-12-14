"""Read-only reconciliation of a pinned drawing register with model frames or plotted layouts."""
from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys

import ezdxf
from ezdxf import bbox
import pypdfium2 as pdfium


def read(path):
    return json.loads(path.read_text('utf-8-sig'))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def norm(t):
    return ''.join(t.split())


def xy(v):
    return tuple(v)[:2]


def member(doc, key, kind=None):
    o = doc.entitydb.get(key)
    require(o is not None and o.is_alive and o.dxf.owner == doc.modelspace().block_record_handle, 'Missing model-space entity: ' + key)
    if kind:
        require(o.dxftype() == kind, 'Unexpected entity type for ' + key)
    return o


def on(doc, e):
    l = doc.layers.get(e.dxf.layer)
    return not (e.dxf.get('invisible', 0) or l.is_off() or l.is_frozen() or not l.dxf.plot)


def measure(doc, h, origin=(0, 0)):
    e = member(doc, h, 'DIMENSION')
    z = e.dxf
    a, b = xy(z.defpoint2), xy(z.defpoint3)
    require(
        on(doc, e)
        and z.dimtype & 15 in (0, 1)
        and tuple(z.extrusion) == (0, 0, 1)
        and max(abs(z.defpoint2.z), abs(z.defpoint3.z)) < .001
        and z.text in ('', '<>')
        and abs(e.override().get('dimlfac', 1) - 1) < 1e-8,
        'Non-planar linear dimension, hidden, or overridden: ' + h,
    )
    deg = z.angle if z.dimtype & 15 == 0 else math.degrees(math.atan2(a[1] - b[1], a[0] - b[0]))
    require(abs(deg / 90 - round(deg / 90)) < 1e-6, 'Non-orthogonal dimension: ' + h)
    k = round(deg / 90) % 2
    l, r = sorted([a[k] - origin[k], b[k] - origin[k]])
    texts = [v.plain_text().strip() for v in e.get_geometry_block().query('MTEXT TEXT') if on(doc, v)]
    require(len(texts) == 1 and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', texts[0]), 'Unreadable dimension block numeric text: ' + h)
    seen = float(texts[0])
    places = e.override().get('dimdec', 0)
    require(r > l and abs(abs(e.get_measurement()) - (r - l)) < .02 and abs(seen - (r - l)) <= .5 * 10 ** (-places) + .0001, 'Measurement or displayed text anomaly: ' + h)
    return dict(h=h, axis=k, baseline=[a[1 - k], b[1 - k]], lo=l, hi=r, mm=r - l, shown=seen)


def frame(d, h, pattern):
    ent = member(d, h, 'INSERT')
    require(
        re.fullmatch(pattern, ent.dxf.name)
        and on(d, ent)
        and abs(ent.dxf.rotation) < .001
        and ent.dxf.xscale > 0
        and ent.dxf.yscale > 0,
        'Unsupported title frame or orientation: ' + h,
    )
    bb = bbox.extents([ent])
    return [*xy(bb.extmin), *xy(bb.extmax)]


def inside(p, rect, pad=.02):
    return rect[0] - pad <= p[0] <= rect[2] + pad and rect[1] - pad <= p[1] <= rect[3] + pad


def point(e):
    if e.dxftype() == 'LINE':
        return xy((e.dxf.start + e.dxf.end) * .5)
    if e.dxftype() == 'DIMENSION':
        return xy(e.dxf.text_midpoint)
    if e.dxftype() in ('ARC', 'CIRCLE'):
        return xy(e.dxf.center)
    if e.dxftype() in ('TEXT', 'MTEXT', 'IMAGE', 'INSERT'):
        return xy(e.dxf.insert)
    if e.dxftype() in ('LWPOLYLINE', 'POLYLINE'):
        b = bbox.extents([e])
        return xy(b.center) if b.has_data else None
    return None


def view_contains(vp, p, layer):
    v = vp.dxf
    if not (
        v.flags & 16384
        and v.view_height > 0
        and v.height > 0
        and v.width > 0
        and v.status >= 0
        and not v.flags & (1 + 65536 + 131072)
        and abs(v.view_twist_angle) < 1e-6
        and tuple(v.view_direction_vector) == (0, 0, 1)
        and math.dist(xy(v.view_target_point), (0, 0)) < .001
        and not vp.is_frozen(layer)
    ):
        return False
    half = v.view_height / 2
    return abs(p[0] - v.view_center_point.x) <= half * v.width / v.height and abs(p[1] - v.view_center_point.y) <= half


def on_paper(q, vp, paper):
    g = q.dxf
    v = vp.dxf
    if (
        g.plot_rotation != 0
        or g.plot_paper_units != 1
        or g.plot_type != 5
        or g.scale_numerator <= 0
        or g.scale_denominator <= 0
        or math.dist((g.paper_width, g.paper_height), paper) > 1
    ):
        return False
    scale = g.scale_numerator / g.scale_denominator
    x, y = xy(v.center)
    for c, size, off, near, far, span in [
        (x, v.width, g.plot_origin_x_offset, g.left_margin, g.right_margin, g.paper_width),
        (y, v.height, g.plot_origin_y_offset, g.bottom_margin, g.top_margin, g.paper_height),
    ]:
        if not (size > 0 and (c - size / 2) * scale + off >= -.02 and (c + size / 2) * scale + off <= span - near - far + .02):
            return False
    return True


def pdf_word(text, s):
    if re.fullmatch('[a-zA-Z0-9_.-]+', s):
        return bool(re.search(r'(?<![a-zA-Z0-9_.-])' + re.escape(s) + r'(?![a-zA-Z0-9_.-])', text))
    return norm(s) in norm(text)


def print_id(pg):
    bitmap = pg.render(scale=.65)
    try:
        return hashlib.sha256(bytes(bitmap.buffer)).hexdigest()
    finally:
        bitmap.close()


def run(task):
    base = task.parent
    j = read(task)
    issues = []
    files = {}
    reports = {}
    lookup = {}
    books = {}
    pdfs = {}
    models = {}
    repeated = []
    chains = []
    links = []
    viewports = {}
    geos = {}
    require(task.is_file(), 'Missing task manifest')

    def pin(info):
        p = (base / info['file']).resolve()
        require(p.is_file() and sha(p) == info['sha256'], 'Input missing or modified: ' + str(info['file']))
        files[info['file']] = info['sha256']
        return p

    def flag(key, msg):
        issues.append([key, msg])

    def check(cond, key, msg):
        if not cond:
            flag(key, msg)

    r = read(pin(j['register']))
    rev = r['revision']
    require(rev and j['revision'] == rev and r['basis'].strip(), 'Missing or mismatched revision/basis')
    for key in ('sheets', 'links', 'chains', 'repeat'):
        require(type(r['counts'][key]) == int and len(r[key]) == r['counts'][key], key + ' count mismatch')
    require(j['books'] and len(r['sheets']) > 0, 'Empty books or sheets')
    ids = {s['id']: s for s in r['sheets']}
    require(len(ids) == len(r['sheets']) and all(ids), 'Empty or duplicate sheet IDs')
    loc = j['bindings']
    require(set(loc) <= set(ids), 'Unregistered sheet IDs in bindings')
    used = set()
    numbers = set()
    for name, book in j['books'].items():
        d = books[name] = ezdxf.readfile(pin(book['dxf']))
        require(d.header.get('$INSUNITS') == 4, name + ' requires millimeter units ($INSUNITS == 4)')
        if 'dwg' in book:
            pin(book['dwg'])
        if 'pdf' in book:
            pdfs[name] = pdfium.PdfDocument(str(pin(book['pdf'])))
        if book['mode'] == 'frame':
            pattern = book['frames']
            inventory = [e.dxf.handle for e in d.modelspace().query('INSERT') if re.fullmatch(pattern, e.dxf.name)]
            models[name] = [(e, p) for e in d.modelspace() if (p := point(e)) is not None and on(d, e)]
        else:
            require(book['mode'] == 'layout', 'Unknown book mode')
            inventory = [l for l in d.layouts.names_in_taborder() if l != 'Model']
            geos[name] = [
                (e.dxf.layer, p)
                for e in d.modelspace()
                if e.dxftype() in ('LINE', 'LWPOLYLINE', 'POLYLINE', 'ARC', 'CIRCLE') and on(d, e) and (p := point(e)) is not None
            ]
        actual = [loc[k]['ref'] for k, s in ids.items() if k in loc and s['book'] == name]
        check(bool(inventory) and Counter(actual) == Counter(inventory), name, 'Missing, duplicate, or extra frames/layouts')
        if name in pdfs:
            check(sorted(loc[k]['page'] for k, s in ids.items() if k in loc and s['book'] == name) == list(range(1, len(pdfs[name]) + 1)), name, 'Incomplete PDF page coverage')
    for spec in j.get('resources', []):
        pin(spec)

    for key, s in ids.items():
        book = s['book']
        title = s['title']
        num = s.get('number', '')
        require(title.strip() and s['discipline'].strip() and book.strip(), 'Register entry missing title, discipline, or book')
        n0 = len(issues)
        if num:
            nk = (book, s['discipline'], norm(num).upper())
            check(nk not in numbers, key, 'Duplicate sheet number in same book/discipline: ' + num)
            numbers.add(nk)
        row = reports[key] = dict(book=book, title=title, number=num, ref=None, tokens_seen=False, status='unmatched')
        if key not in loc or book not in books:
            flag(key, 'Register sheet has no matched drawing binding')
            continue
        info = loc[key]
        ref = info['ref']
        d = books[book]
        cfg = j['books'][book]
        row['ref'] = ref
        check((book, ref) not in used, key, 'Frame or layout claimed by multiple register entries')
        used.add((book, ref))
        if cfg['mode'] == 'frame':
            expect = s.get('placement', {})
            check(expect.get('ref') == ref and expect.get('heading') == info.get('heading'), key, 'Model frame ref or heading mismatches register placement')
            check(expect.get('page') == info.get('page'), key, 'Bound page mismatches register placement')
            rect = frame(d, ref, cfg['frames'])
            row['frame'] = rect
            group = [e for e, p in models[book] if inside(p, rect) and e.dxf.handle != ref]
            texts = [o.plain_text() for o in group if o.dxftype() in ('MTEXT', 'TEXT')]
            if 'heading' in info:
                label = member(d, info['heading'])
                # Upper caption can lie outside the plotted frame.
                vx, vy = xy(label.dxf.insert)
                h = rect[3] - rect[1]
                check(
                    on(d, label)
                    and rect[0] <= vx <= rect[2]
                    and rect[1] <= vy <= rect[3] + .35 * h
                    and norm(label.plain_text()) == norm(info.get('source_title', title)),
                    key,
                    'External frame heading mismatch',
                )
                row['heading'] = label.plain_text()
                texts.append(row['heading'])
            witnesses = [
                o.dxf.handle
                for o in group
                if o.dxftype() in ('LINE', 'INSERT', 'LWPOLYLINE', 'POLYLINE', 'ARC', 'CIRCLE') and re.fullmatch(cfg['content_layers'], o.dxf.layer)
            ]
            if 'dimensions' in expect:
                check(expect['dimensions'] == sum(o.dxftype() == 'DIMENSION' for o in group), key, 'Frame dimension count mismatches register')
            row.update(geometry=len(witnesses), sample=witnesses[:3], dimensions=sum(o.dxftype() == 'DIMENSION' for o in group))
            if s['kind'] == 'drawing':
                check(len(witnesses) >= 3, key, 'Insufficient project geometry inside frame')
            if s['kind'] == 'table':
                check(len(texts) >= 3, key, 'Insufficient table text entries')
        else:
            q = d.layouts.get(ref)
            texts = [o.plain_text() for o in q.query('MTEXT TEXT') if on(d, o)]
            check(ref == num and norm(title) in map(norm, texts), key, 'Layout name or title mismatch')
            if s['kind'] == 'drawing':
                vv = [v for v in q.query('VIEWPORT') if v.dxf.flags & 16384]
                viewports[key] = vv
                check(bool(vv), key, 'Missing locked viewport')
                for v in vv:
                    check(on_paper(q, v, s['paper']), key, 'Viewport exceeds printable area or unsupported plot setup: ' + v.dxf.handle)
                    check(sum(view_contains(v, pt, lay) for lay, pt in geos[book]) >= 3, key, 'Viewport lacks visible geometry or unsupported projection')
            if s['kind'] == 'table':
                check(len(texts) >= 3, key, 'Insufficient table text entries')
        require(s['kind'] in ('drawing', 'cover', 'table', 'general'), 'Invalid sheet kind')
        cad = [norm(t) for t in texts]
        printed = ''
        zone = None
        if book in pdfs and 1 <= info['page'] <= len(pdfs[book]):
            pg = pdfs[book][info['page'] - 1]
            tp = pg.get_textpage()
            printed = tp.get_text_range(0, tp.count_chars()) if tp.count_chars() else ''
            if num:
                rect_mm = s.get('number_zone', cfg.get('number_zone'))
                require(rect_mm and len(rect_mm) == 4 and 0 <= rect_mm[0] < rect_mm[2] <= s['paper'][0] and 0 <= rect_mm[1] < rect_mm[3] <= s['paper'][1], key + ' missing valid number_zone')
                zone = norm(tp.get_text_bounded(*[mm * 72 / 25.4 for mm in rect_mm]))
                row['number_seen'] = zone
                check(norm(num) == zone, key, 'Title-block sheet number mismatch: ' + str(zone))
            row['page'] = info['page']
            row['print_id'] = print_id(pg)
            if cfg['mode'] == 'frame':
                check(expect.get('print_id') == row['print_id'], key, 'Plot raster mismatches verified single sheet or print_id missing')
            check(len(s['paper']) == 2 and math.dist([v * 25.4 / 72 for v in pg.get_size()], s['paper']) < 1, key, 'PDF paper size mismatches register')
        else:
            flag(key, 'No corresponding PDF page')
        if cfg['mode'] == 'layout':
            check([x for x in d.layouts.names_in_taborder() if x != 'Model'].index(ref) + 1 == info['page'], key, 'Layout tab order mismatches PDF page order')
        tokens = s['tokens']
        require(isinstance(tokens, list) and all(norm(t) for t in tokens), key + ' blank token in tokens')
        if not tokens:
            flag(key, 'Missing sheet identification tokens; manual review required')
        if num:
            tokens = tokens + [num]
        for phrase in tokens:
            word = norm(phrase)
            check(any(word == v for v in cad), key, 'Missing exact token in CAD: ' + phrase)
            check(pdf_word(printed, phrase), key, 'Missing token in PDF: ' + phrase)
        row['tokens_seen'] = bool(tokens) and all(pdf_word(printed, v) for v in tokens)
        row['numbered'] = bool(num and zone == norm(num))
        if 'features' in s:
            features = s['features']
            require(features and all(norm(a) for a in features), 'Empty feature text')
            row['feature_checks'] = [dict(word=w, cad=norm(w) in cad, pdf=pdf_word(printed, w)) for w in features]
            for item in row['feature_checks']:
                check(item['pdf'] and item['cad'], key, 'Distinguishing feature missing in CAD or PDF: ' + item['word'])
        if not num and s['kind'] == 'drawing':
            flag(key, 'No unique plotted sheet number; verify external heading and identically titled sheets')
        lookup[key] = (cad, printed)
        row['status'] = 'needs_review' if len(issues) > n0 else 'matched'

    linkset = set()
    for v in r['links']:
        x, y = v['from'], v['to']
        tag = v['tag']
        start = len(issues)
        require(x in ids and y in ids and x != y and norm(tag), 'Invalid link registration')
        require((x, norm(tag), y) not in linkset, 'Duplicate link registration')
        linkset.add((x, norm(tag), y))
        check(x in lookup and y in lookup, x, 'Callout missing source or target sheet: ' + y)
        for k, word in [(x, tag), (y, v['target'])]:
            require(norm(word), k + ' empty callout identifier')
            if k in lookup:
                cad, printed = lookup[k]
                check(norm(word) in cad and pdf_word(printed, word), x, 'Callout text mismatch on ' + k + ': ' + word)
                check(reports[k]['status'] == 'matched', x, 'Linked sheet itself requires review: ' + k)
        if 'view' in v and y in lookup:
            dy = books[ids[y]['book']]
            lab = v['view']
            candidates = []
            for o in dy.modelspace().query('MTEXT TEXT'):
                if not on(dy, o) or norm(o.plain_text()) != norm(lab):
                    continue
                if any(view_contains(vp, point(o), o.dxf.layer) for vp in viewports.get(y, [])):
                    candidates.append(o.dxf.handle)
            check(len(candidates) == 1 and pdf_word(lookup[y][1], lab), x, 'Sub-view callout mismatch: ' + y + ' ' + lab)
        if v.get('number'):
            check(
                v['number'] == ids[y].get('number')
                and x in lookup
                and norm(v['number']) in lookup[x][0]
                and pdf_word(lookup[x][1], v['number']),
                x,
                'Callout target sheet number mismatch: ' + y,
            )
        links.append(dict(source=x, target=y, tag=tag, view=v.get('view'), ok=len(issues) == start))

    def dim_of(key, h, origin=(0, 0)):
        require(key in lookup, key + ' dimension sheet not matched')
        d = books[ids[key]['book']]
        e = member(d, h, 'DIMENSION')
        if 'frame' in reports[key]:
            require(inside(point(e), reports[key]['frame']), key + ' dimension outside registered frame: ' + h)
        else:
            require(any(view_contains(v, point(e), e.dxf.layer) for v in viewports.get(key, [])), key + ' dimension outside visible viewport: ' + h)
            require(e.dxf.layer in ids[key]['dim_layers'], key + ' dimension not on registered dim_layers: ' + h)
        return measure(d, h, origin)

    for g in r['repeat']:
        ks = g['sheets']
        anchors = g['anchors']
        require(len(ks) == len(set(ks)) == len(anchors) >= 2 and len(g['groups']) == g['count'] > 0, 'Invalid repeat registration')
        orig = []
        for k, a in zip(ks, anchors):
            if isinstance(a, str):
                o = member(books[ids[k]['book']], a, 'LINE')
                require(inside(xy(o.dxf.start), reports[k]['frame']), k + ' anchor line outside frame')
                orig.append(xy(o.dxf.start))
            else:
                require(len(a) == 2 and all(math.isfinite(v) for v in a), k + ' invalid translation anchor')
                orig.append(a)
        seen = set()
        cross = g.get('cross_offsets')
        if cross is not None:
            require(len(cross) == len(g['groups']), 'cross_offsets group count mismatch')
        for gi, hs in enumerate(g['groups']):
            require(len(hs) == len(ks) and not any((k, h) in seen for k, h in zip(ks, hs)), 'Repeat group missing or duplicate handle')
            seen.update(zip(ks, hs))
            vals = [dim_of(k, h, p) for k, h, p in zip(ks, hs, orig)]
            diff = max(abs(t[a] - vals[0][a]) for t in vals for a in ('lo', 'hi'))
            # A translated dimension of equal length can still belong to the wrong row.
            observed = [sorted(v - o[1 - t['axis']] for v in t['baseline']) for o, t in zip(orig, vals)]
            expected = cross[gi] if cross is not None else [observed[0]] * len(vals)
            require(
                len(expected) == len(ks)
                and all(len(pair) == 2 and all(type(u) in (float, int) and math.isfinite(u) for u in pair) for pair in expected),
                'Invalid cross_offsets entry',
            )
            drift = max(abs(a - b) for actual, want in zip(observed, expected) for a, b in zip(actual, sorted(want)))
            ok = drift <= .02 and diff <= .02 and len({t['axis'] for t in vals}) == 1 and len({t['shown'] for t in vals}) == 1
            check(ok, g['id'], 'Repeat span position or displayed text differs: ' + str(hs))
            repeated.append(dict(id=g['id'], handles=hs, delta=diff, cross_delta=drift, ok=ok))

    require(len(set(c['id'] for c in r['chains'])) == len(r['chains']), 'Duplicate chain ID')
    for c in r['chains']:
        k = c['sheet']
        seq = c['parts']
        name = c['id']
        required = c['gaps']
        require(
            seq
            and len(seq) == len(set(seq))
            and c['total'] not in seq
            and len(required) == len(seq) + 1
            and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in required),
            name + ' invalid chain segments or gaps',
        )
        total = dim_of(k, c['total'])
        pieces = [dim_of(k, h) for h in seq]
        transverse = c['baselines']
        require(len(transverse) == 2 and all(math.isfinite(x) for x in transverse), name + ' requires two transverse baseline coordinates')
        aligned = all(abs(v - transverse[int(j > 0)]) <= .02 for j, item in enumerate([total] + pieces) for v in item['baseline'])
        check(aligned, name, 'Cross-row mismatch or transverse baseline drift')
        gaps = [b['lo'] - a['hi'] for a, b in zip(pieces, pieces[1:])]
        gaps = [pieces[0]['lo'] - total['lo'], *gaps, total['hi'] - pieces[-1]['hi']]
        actual = sum(o['mm'] for o in pieces) + sum(required) - total['mm']
        delta = sum(o['shown'] for o in pieces) + sum(required) - total['shown']
        ok = aligned and all(t['axis'] == total['axis'] for t in pieces) and max(abs(x - y) for x, y in zip(gaps, required)) <= .02 and abs(actual) <= .02
        check(ok, name, 'Segment endpoints, gaps, or overall total failed to close')
        check(abs(delta) < 1e-6, name, 'Displayed dimension block sum differs from total by %.4f mm; check rounding and gaps' % delta)
        chains.append(dict(id=name, sheet=k, parts=pieces, total=total, gaps=gaps, expected=required, geometry_ok=ok, raw_delta=actual, block_label_delta=round(delta, 6)))

    return dict(
        revision=rev,
        book_hashes={n: {a: b[a]['sha256'] for a in ('dxf', 'dwg', 'pdf') if a in b} for n, b in j['books'].items()},
        checker=sha(Path(__file__)),
        task=sha(task),
        basis=r['basis'],
        files=files,
        ok=not issues,
        release=False,
        issues=issues,
        pages=reports,
        counts=dict(Counter(z['status'] for z in reports.values())),
        links=links,
        repeat=repeated,
        chains=chains,
        limits='Verifies registration, title frames, target tokens, listed repeat spans, and chain sums only. Frame positioning uses direct entities; covers and notes require manual review. Segment label sums come from CAD anonymous blocks rather than PDF text extraction. File hashes do not prove raster print quality, CTB application, masking, buildability, or external sign-off.',
    )


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('setcheck <set_task.json> <new_result.json>')
    target = Path(sys.argv[2])
    if target.exists():
        raise SystemExit('Target output file already exists')
    report = run(Path(sys.argv[1]))
    try:
        report['input_rel'] = Path(os.path.relpath(Path(sys.argv[1]).resolve(), target.resolve().parent)).as_posix()
    except ValueError:
        report['input_rel'] = None
    with target.open('x', encoding='utf8') as f:
        json.dump(report, f, ensure_ascii=False, allow_nan=False, indent=1)
    print(report['counts'], 'links', len(report['links']), 'repeat', len(report['repeat']), 'chains', len(report['chains']), 'issues', len(report['issues']))
    if not report['ok']:
        raise SystemExit(2)
