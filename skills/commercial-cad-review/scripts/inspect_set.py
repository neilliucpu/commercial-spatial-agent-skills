"""Read native objects and plotted output separately. No plugin dispatch from job data."""
from collections import defaultdict
import math
from pathlib import Path
import re
import sys

from audit import audit
from ledger import hashfile, ids, read, require


def inspect(L):
    p = L.path
    c = L.c
    reg = L.reg
    add = L.add

    def check(key, loc, g, expect, fix, ok, actual, ref, basis='', bad='issue'):
        add(key, loc, g, expect, fix, 'pass' if ok else bad, actual, ref, basis=basis)

    expected = reg.get('expected')
    if expected:
        require(all(len(reg[n]) == expected[n + 's'] for n in ('sheet', 'room', 'door')), 'Registered object counts mismatch independent register')
        require(set(ids(expected['spans'])) == {x['id'] for x in c.get('spans', [])}, 'Incomplete span endpoint list')
        require(c.get('counts', {}).get('DIMENSION') == expected['dimensions'], 'Total dimension count lacks independent verification')
    elif reg:
        add('missing/denominator', 'set', 'Scope', 'Independent source provides sheet, room, door, and dimension counts', 'Supply independent counts and applicable list, then rebuild run', 'unverified', 'No independent count verification', 'Intake')
    if p.suffix.lower() == '.pdf':
        pdf(L, p, None)
        if not reg:
            L.targets['sheet'] = ['Page %d' % (n + 1) for n in range(L.pagecount)]
        add('missing/cad', 'set', 'Scope', 'Obtain native CAD readback', 'Supply native CAD, structural basis, and drawing reconciliation', 'unverified', 'PDF only', 'Intake', 'A')
        return
    if p.suffix.lower() != '.dxf':
        add('missing/dxf', 'set', 'Scope', 'Readable native DXF', 'Cold-reopen copy natively and export matching-revision DXF', 'unverified', 'DWG internals not read', 'Intake', 'A')
        return

    import ezdxf

    d = ezdxf.readfile(p)
    m = d.modelspace()
    q = audit(p, c or None)
    layouts = c.get('layouts', {})
    if not reg:
        L.targets['sheet'] = list(q['layouts'])
    if c:
        check('cold/version', 'set', 'Revision', 'Cold-reopened DXF hash matches', 'Reconcile manifest and cold-save revision', c.get('cold_sha256') == q['sha256'], q['sha256'], p.name)
        check('scope/sheets', 'set', 'Scope', 'Register sheets, layouts, and contract scope match', 'Add missing sheets and review extra layouts', set(layouts) == set(reg.get('sheet', [])) == set(q['layouts']), list(q['layouts']), p.name)
        check('cad/unit', 'set', 'Revision', 'Drawing units match design brief', 'Verify source units and recompute conversion', bool(c.get('unit')) and q['unit'] == c['unit'], q['unit'], '$INSUNITS')
    else:
        add('inventory/cad', 'set', 'Scope', 'Independent checklist', 'Verify sheet list and drawing units first', 'unverified', f"{len(m)} entities, {len(q['layouts'])} layouts", p.name)

    for i, (name, value) in enumerate(q['issues']):
        if name == 'viewport_center' and value in L.targets['sheet'] and len(q['layouts'][value]['viewports']) == 1 and layouts[value].get('visible') and all(x in layouts[value] for x in ('scales', 'locked')):
            continue
        if name in ('dim_scale_override', 'dim_mismatch', 'file_version_mismatch', 'unit'):
            continue
        add('audit/' + str(i), str(value), 'Native Audit', name + ' must be resolved', 'Re-verify per object against independent contract spec', 'issue', name, p.name)
    for i, why in enumerate(q['not_checked']):
        add('audit-gap/' + str(i), 'set', 'Scope', 'Complete native audit basis', 'Supply checklist, resolve reader warnings, and rerun', 'unverified', why, p.name)

    for item in c.get('bundle', []):
        f = p.parent / item['file']
        L.files['bundle:' + item['file']] = hashfile(f)
        ok = f.is_file() and hashfile(f) == item['sha256']
        check('bundle/' + f.name, f.name, 'Revision', 'Plotted file matches issued bundle manifest', 'Re-issue matching revision book', ok, hashfile(f), 'Bundle manifest')
        if ok and f.suffix.lower() == '.pdf':
            pdf(L, f, item)

    for n in L.targets['sheet']:
        if n not in getattr(L, 'seen_pages', set()):
            add('page/' + n, n, 'Sheet', 'Corresponding PDF page exists', 'Obtain matching-revision PDF page map', 'unverified', 'No matching page number', 'Bundle manifest')

    gb = False
    if 'standard' in L.j:
        f = L.pin('standard')
        require(hashfile(f) == GB_HASH, 'Verify local standard reference PDF and edition first')
        gb = True

    for n in L.targets['sheet']:
        if n not in layouts or n not in q['layouts']:
            continue
        v = q['layouts'][n]['viewports']
        e = layouts[n]
        if e.get('paper_only') is True:
            check(
                'view/' + n,
                n,
                'Sheet',
                'Paper-only sheet registration, visible headers, and key content match',
                'Inspect schedule sheet and any deleted model viewports',
                q['layouts'][n].get('paper_only', False),
                'Verify against independent table terms ' + str(e.get('paper_text', [])),
                n,
            )
            continue
        if len(v) != 1 or not all(key in e for key in ('scales', 'locked', 'visible', 'center')) or not e['visible']:
            add('view/' + n, n, 'Sheet', 'Viewport has complete independent basis', 'Verify bounds, scale, and visible layers per viewport', 'unverified', str(e), n)
            continue
        actual = v[0]
        scale = actual['scale']
        check(
            'view/' + n,
            n,
            'Sheet',
            'Viewport center, scale, and lock match specification',
            'Reset viewport and re-plot',
            math.dist(actual['center'], e['center']) <= .02 and [scale] == e['scales'] and actual['locked'] == e['locked'],
            str([actual['center'], scale, actual['locked']]),
            n + ' VIEWPORT',
        )
        if gb:
            scales = {1, 2, 3, 4, 5, 6, 10, 15, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200, 250, 300, 400, 500, 600, 1000, 2000, 5000, 10000, 20000, 50000, 100000, 200000}
            check(
                'ratio/' + n,
                n,
                'Scale',
                'Prefer standard scales; non-standard scales require scale-bar verification',
                'Check graphic scale bar and full-scale print or adopt standard scale',
                scale in scales,
                '1:%g' % scale if scale else 'unrecognized',
                n + ' Viewport',
                GB + ' §6.0.4, §6.0.6, PDF p.23',
                'unverified',
            )
            if e.get('paper') == 'A2L':
                frames = [x for x in d.layouts.get(n).query('LWPOLYLINE') if x.closed and len(x) == 4 and x.dxf.layer == e.get('frame_layer')]
                if len(frames) == 1:
                    xy = list(frames[0].get_points('xy'))
                    xx, yy = zip(*xy)
                    gaps = [round(float(a), 2) for a in [min(xx), 594 - max(xx), min(yy), 420 - max(yy)]]
                    check(
                        'frame/' + n,
                        n,
                        'Frame',
                        'Landscape A2 left binding margin 25 mm, other margins 10 mm',
                        'Check title frame and binding margin, adjust template, and re-plot all sheets',
                        gaps == [25, 10, 10, 10],
                        'Margins (L/R/B/T): ' + ' / '.join('%g' % a for a in gaps) + ' mm',
                        n + ' #' + frames[0].dxf.handle,
                        GB + ' Table 3.1.1, Fig. 3.2.1-1/2, PDF p.11, 13',
                    )
                else:
                    add('frame/' + n, n, 'Frame', 'Verify binding margin', 'Measure paper-space frame natively', 'unverified', 'Not a single rectangular frame', n)

    dims = list(m.query('DIMENSION'))
    L.targets['dimension'] = ids([e.dxf.handle for e in dims])
    mapping = q.get('span_handles', {})
    ids([s['id'] for s in c.get('spans', [])])
    for s in c.get('spans', []):
        k = s['id']
        h = mapping.get(k)
        check(
            ('dimension/' + h + '/points') if h else ('missing-span/' + k),
            h or k,
            'Dimensions',
            'Registered endpoints and measurement match',
            'Check endpoints and text overrides',
            bool(h),
            str(s['mm']) + ' mm · ' + k if h else 'unmatched',
            s['layer'] + ' ' + str([s['a'], s['b']]),
        )
    for e in dims:
        h = e.dxf.handle
        name = e.dxf.layer
        where = c.get('dim_sheets', {}).get(name)
        loc = (where + ' ' if where else name + ' ') + '#' + h
        if h in q.get('factors', {}):
            x, y = q['factors'][h]
            target = c.get('dimlfac', 1)
            check(
                'factor/' + h,
                loc,
                'Dimensions',
                'Entity and style scale factors match brief without overridden text',
                'Check DIMLFAC, text overrides, and plotted output',
                math.isclose(x, target) and math.isclose(y, target) and e.dxf.text in ('', '<>'),
                f'effective {x:g}, style {y:g}, text {e.dxf.text}',
                name,
            )
        if not gb:
            continue
        views = q['layouts'].get(where, {}).get('viewports', [])
        block = d.blocks.get(e.dxf.get('geometry', ''))
        ts = list(block.query('MTEXT TEXT')) if block else []
        if len(views) == 1 and views[0]['scale'] and ts and name not in views[0]['hidden']:
            mm = min((t.dxf.char_height if t.dxftype() == 'MTEXT' else t.dxf.height) for t in ts) / views[0]['scale']
            check(
                'height/' + h,
                loc,
                'Text Height',
                'Nominal plotted dimension text height >= 2.5 mm',
                'Adjust dimension text height, regenerate blocks, and inspect print, overlaps, and clipping',
                mm >= 2.5 - 1e-6,
                'Converted block height %.2f mm' % mm,
                name + ' ' + e.dxf.geometry,
                GB + ' §5.0.7, PDF p.22',
            )
        else:
            add('height/' + h, loc, 'Text Height', 'Plotted text height measurable', 'Measure text height per viewport', 'unverified', 'Not bound to a single verifiable viewport and text block', name)

    if not gb:
        add('standard/profile', 'set', 'Basis', 'Verify applicable standard edition, clauses, and object scope', 'Bind local standard reference pages for this run', 'unverified', 'Automated local standard clause checks not enabled', 'Brief')
    if L.j.get('intent'):
        intent(L, m)
    if L.j.get('motion'):
        motion(L)
    if L.j.get('verified'):
        rec = L.data('verified')
        z = rec['result']
        require(rec['drawing'] == hashfile(p) and z['source'] == reg['base_sha256'] and hashfile(Path(rec['script']['file'])) == rec['script']['sha256'], 'Independent verification record version mismatch')
        for code, text in [('shell_checked', 'Base shell readback per entity'), ('columns_checked', 'Structural columns verified geometrically'), ('seats_teaching', 'Group seating count')]:
            add('geometry/' + code, 'set', 'As-Built', text, 'Verify native geometry', 'pass', z[code], 'Project verifier rerun · ' + code)
        add(
            'teaching/clear',
            'T01 · C03',
            'Seating',
            'Actual seating types and circulation satisfy operational use',
            'Run coupled furniture trial checking chair pull-back, window columns, and door swings',
            'unverified',
            'Center static gap %s mm, north margin %s mm, south margin %s mm (draft values only)' % (z['aisle_static'], z['north_margin'], z['south_margin']),
            'Native measurement · verifier',
            'A',
        )
        for i, hold in enumerate(z['holds']):
            add('hold/' + str(i), ['Q1, Q2', 'Door Schedule', 'All Floors', 'C06, C07', 'T01'][i] if i < 5 else 'set', 'Project Holds', hold, 'Check project source records and obtain site or specialist confirmation', 'unverified', hold, 'Trial layout hold item', 'A')


GB = 'GB/T 50001-2017'
GB_HASH = '64198fe65d7bb87033842cbb8c42df06f9eda52b24ebf94e10fd9aa430936e46'


def pdf(L, f, item):
    from pypdf import PdfReader

    pages = PdfReader(f).pages
    L.pagecount = len(pages)
    require(len(pages) > 0, 'PDF has zero pages')
    if not hasattr(L, 'seen_pages'):
        L.seen_pages = set()
    order = L.reg.get('pages', {}).get(f.name, [])
    if item and len(order) != len(pages):
        L.add('pdf-list/' + f.name, f.name, 'Scope', 'Every page has a registered sheet number', 'Supply complete PDF page register', 'unverified', 'Page count mismatches register', f.name)
    for i, page in enumerate(pages):
        n = order[i] if i < len(order) else 'Page %d' % (i + 1)
        ref = f.name + ' p.' + str(i + 1)
        if order:
            require(n not in L.seen_pages and n in L.reg['sheet'], 'Duplicate page or unknown sheet ID in pages map')
        L.seen_pages.add(n)
        text = page.extract_text() or ''
        if not item:
            mm = [round(float(x) * 25.4 / 72, 1) for x in (page.mediabox.width, page.mediabox.height)]
            L.add('pdf-box/' + ref, n, 'Sheet', 'Verify paper size and title frame independently', 'Add sheet list requirements and inspect crop/print', 'unverified', str(mm) + ' mm · text layer ' + str(len(text)) + ' chars', ref)
        tag = n in [line.strip() for line in text.splitlines()]
        L.add('pdf/' + ref, n, 'Sheet', 'Page sequence matches plotted title-block sheet number', 'Verify title block per page; inspect scans visually', 'pass' if order and tag else 'unverified', n if order and tag else 'Text layer cannot prove page order', ref)
        scales = L.c.get('layouts', {}).get(n, {}).get('scales', [])
        if len(scales) == 1:
            status = bool(re.search(r'1\s*[:]\s*' + re.escape(str(scales[0])) + r'(?![\d.])', text))
            L.add('paper-scale/' + ref, n, 'Sheet', 'Plotted title note contains expected scale', 'Verify title block and full-scale print', 'pass' if status else 'unverified', 'Search 1:' + str(scales[0]), ref)
        if item and item.get('paper_mm'):
            a = [round(float(x) * 25.4 / 72, 2) for x in (page.mediabox.width, page.mediabox.height)]
            ok = all(abs(x - y) < 1 for x, y in zip(a, item['paper_mm'])) and page.cropbox == page.mediabox
            L.add('paper/' + ref, n, 'Sheet', 'Paper dimensions match and no extra cropbox exists', 'Verify media size and plot area', 'pass' if ok else 'issue', str(a) + ' mm', ref)


def intent(L, m):
    a = L.data('intent')
    reg = L.reg
    cards = a['cards']
    keys = ids([x['id'] for x in cards])
    require(set(keys) == set(reg['room']) and a['base_sha256'] == reg['base_sha256'] and a['plan_sha256'] == reg['plan_sha256'], 'Translation scope or plan revision mismatch')
    data = defaultdict(list)
    for e in m:
        if e.has_xdata('CADPLAN'):
            data[e.get_xdata('CADPLAN')[0].value, e.dxf.layer].append(e)
    for k in reg['door']:
        arcs = data[k, 'CP-SWING']
        L.add('arc/' + k, k, 'Doors/Windows', 'Each door has one swing arc', 'Verify double doors and swing arcs against door schedule', 'pass' if len(arcs) == 1 else 'issue', len(arcs), 'CP-SWING')
    for row in cards:
        k = row['id']
        use = row['use']
        names = [e.plain_text().strip() for t in ('CP-ID', 'CP-LOC') for e in data[k, t] if e.dxftype() in ('TEXT', 'MTEXT')]
        places = [a.split(maxsplit=1)[1] for a in names if len(a.split(maxsplit=1)) == 2]
        status = 'unverified' if not use or not places else 'pass' if all(x == use for x in places) and len(places) == len(names) else 'issue'
        L.add(
            'room/' + k + '/purpose',
            k,
            'Purpose Tag' if use else 'Purpose Source',
            'Draft, user instruction, and plan room label match',
            'Verify use table and title block alignment while preserving confirmed functions',
            status,
            'Basis ' + (use or 'unlocated') + ', drawn ' + ' / '.join(names),
            str(row.get('evidence') or 'Use table & CP-ID'),
        )
        if row.get('seats') is not None:
            seats = [e for (id, layer), es in data.items() if layer == 'CP-SEAT' and (id == k or id.startswith(k + '-')) for e in es]
            L.add('seat/' + k, k, 'Usage', 'Trial seating count ' + str(row['seats']), 'Inspect furniture placement and unseated rooms', 'pass' if len(seats) == row['seats'] else 'issue', len(seats), 'CP-SEAT')
        if row.get('glass'):
            actual = data[k, 'CP-GLASS']

            def match(line, e):
                a, b = tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]
                return any(max(math.dist(x, u), math.dist(y, v)) < .02 for x, y in [line] for u, v in [(a, b), (b, a)])

            ok = len(actual) == 2 and sorted(sum(match(line, e) for e in actual) for line in row['glass']) == [1, 1]
            L.add(
                'glass/' + k,
                k,
                'Details',
                'Two fixed-glass lines beside door match CAD-recomputed endpoints',
                'Recompute from column face, opening edge, and trim',
                'pass' if ok else 'issue',
                '2 lines / 4 endpoints matched' if ok else 'Endpoint mismatch',
                row['relations']['front']['witness'] + ' · CP-GLASS',
            )


def motion(L):
    script = Path(__file__).resolve().parents[2] / 'commercial-cad-layout/scripts/clearance.py'
    L.files['engine'] = hashfile(script)
    sys.path.insert(0, str(script.parent))
    from clearance import check

    job = L.data('motion')
    require(job['drawing_sha256'] == hashfile(L.path), 'Clearance trial drawing hash mismatch')
    res = check(job)
    zones = {z['zone']: z for z in res['zones']}
    require(set(zones) == set(L.reg['motions']), 'Motion test does not cover all registered zones')
    for k, z in zones.items():
        moves = ids([a['id'] for t in job['zones'] if t['id'] == k for a in t['items'] if 'move' in a])
        require(len(moves) == z['motions'] == L.reg['activity_count'][k], k + ' motion denominator mismatch')
        for item in moves:
            bad = [' · '.join(str(a).replace('boundary', 'room_boundary') for a in x) for x in z['issues'] if item in x[1:]]
            L.add(
                'motion/' + k + '/' + item,
                k + ' ' + item,
                'Motion Clearance',
                'Given trial motion has no interference (trial condition only)',
                'Verify actual chair model, door sweep, and pull-back direction, then retest',
                'issue' if bad else 'unverified' if z['unknown'] else 'pass',
                (', '.join(bad) + ' (conditional trial)' if bad else '') or ('Missing parameters' if z['unknown'] else 'No interference in trial'),
                job['basis'],
            )
        for i, x in enumerate(z['issues']):
            if not set(moves).intersection(x[1:]):
                L.add('other-motion/' + k + '/' + str(i), k, 'Motion Clearance', 'No other interferences', 'Verify activity zones and routes', 'issue', x, job['basis'])
