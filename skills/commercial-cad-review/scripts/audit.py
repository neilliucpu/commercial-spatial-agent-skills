"""Read-only inspection. Compare a cold DXF with a separate brief. Never approve construction."""
from collections import Counter
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import sys

import ezdxf


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def factor(e):
    # Effective per-entity override takes precedence over the style.
    return float(e.override().get('dimlfac', 1)), float(e.doc.dimstyles.get(e.dxf.dimstyle).dxf.dimlfac)


def audit(path, job):
    messages = []

    class Capture(logging.Handler):
        def emit(self, record):
            messages.append(record.getMessage())

    logger = logging.getLogger('ezdxf')
    handler = Capture(logging.WARNING)
    logger.addHandler(handler)
    try:
        d = ezdxf.readfile(path)
    finally:
        logger.removeHandler(handler)
    m = d.modelspace()
    problems = []
    unknown = []
    tested = []
    layouts = {}
    if messages:
        unknown.append('reader_diagnostics')
    if any('non-unique entity handle' in x.lower() for x in messages):
        problems.append(['duplicate_handle', 'Re-verify via native reload and spatial coordinates; do not rely on handle alone'])
    for l in d.layouts:
        if l.name == 'Model':
            continue
        views = [v for v in l.query('VIEWPORT') if v.dxf.id > 1 or (v.dxf.id == 0 and v.dxf.layer != '0')]
        layouts[l.name] = dict(
            content=sum(e.dxftype() != 'VIEWPORT' for e in l),
            viewports=[
                dict(
                    layer=v.dxf.layer,
                    center=list(v.dxf.view_center_point)[:2],
                    target=list(v.dxf.view_target_point),
                    twist=v.dxf.view_twist_angle,
                    locked=bool(v.dxf.flags & 16384),
                    scale=round(v.dxf.view_height / v.dxf.height, 6) if v.dxf.height else None,
                    hidden=v.frozen_layers,
                )
                for v in views
            ],
        )
    report = dict(
        sha256=sha(path),
        unit=d.header.get('$INSUNITS'),
        model=len(m),
        types=dict(Counter(e.dxftype() for e in m)),
        layouts=layouts,
        off_or_frozen=[l.dxf.name for l in d.layers if l.is_off() or l.is_frozen()],
        issues=problems,
        not_checked=unknown,
        checks=tested,
        release=False,
    )
    report['reader_warnings'] = dict(Counter(messages))
    if job is None:
        report['status'] = 'inventory_attention' if problems else 'inventory_only'
        return report

    def issue(key, value):
        problems.append([key, value])

    if not job.get('revision') or not job.get('basis'):
        raise ValueError('Spec requires revision and independent basis')
    report['revision'] = job['revision']
    report['basis'] = job['basis']
    if 'cold_sha256' in job or job.get('bundle'):
        tested.append('cold_sha256')
        if report['sha256'] != job.get('cold_sha256'):
            issue('file_version_mismatch', path.name)
    if job.get('unit') and report['unit'] != job['unit']:
        issue('unit', report['unit'])
    if job.get('layouts'):
        tested.append('layouts')
        for n, expect in job['layouts'].items():
            if n not in layouts:
                issue('missing_layout', n)
                continue
            a = layouts[n]
            vs = a['viewports']
            if expect.get('paper_only') is True:
                sheet = d.layouts.get(n)
                # Core Console sometimes resets code 69 to zero even on the automatic paper viewport.
                raw = list(sheet.query('VIEWPORT'))
                size = expect.get('paper_mm', [])
                if (
                    len(size) != 2
                    or min(size) <= 0
                    or expect.get('scales') != []
                    or expect.get('visible')
                    or 'center' in expect
                    or expect.get('locked')
                ):
                    issue('paper_only_conflict', n)
                    continue
                if raw:
                    v = raw[0].dxf
                    auto = (
                        v.id == 1
                        or (
                            v.id == 0
                            and v.status == 0
                            and v.layer.casefold() in ('0', 'viewports')
                            and abs(v.width - size[0] * 1.1) < .02
                            and abs(v.height - size[1] * 1.1) < .02
                            and abs(v.view_height - v.height) < .02
                            and math.dist(tuple(v.center)[:2], tuple(v.view_center_point)[:2]) < .02
                            and not v.flags & 16384
                        )
                    )
                    if len(raw) != 1 or not auto:
                        issue('paper_only_viewport', n)
                terms = expect.get('paper_text', [])
                words = [
                    ''.join(t.plain_text().split())
                    for t in sheet.query('MTEXT TEXT')
                    if not t.dxf.invisible
                    and d.layers.get(t.dxf.layer).dxf.plot
                    and not d.layers.get(t.dxf.layer).is_off()
                    and not d.layers.get(t.dxf.layer).is_frozen()
                ]
                if not a['content'] or not words:
                    issue('empty_layout', n)
                if not isinstance(terms, list) or len(set(terms)) < 2 or not all(
                    t.strip() and any(''.join(t.split()) in v for v in words) for t in terms
                ):
                    issue('paper_only_text_missing', n)
                a['paper_only'] = not any(v == n for k, v in problems)
                if a['paper_only']:
                    a['viewports'] = []
                continue
            if not vs and not a['content']:
                issue('empty_layout', n)
            if 'scales' in expect:
                if sorted(expect['scales']) != sorted(v['scale'] or 0 for v in vs):
                    issue('scale_or_viewport_count', n)
            if expect.get('locked') and (not vs or not all(v['locked'] for v in vs)):
                issue('viewport_unlocked', n)
            if 'center' in expect:
                c = expect['center']
                if len(vs) != 1 or len(c) != 2 or math.dist(vs[0]['center'], c) > .02:
                    issue('viewport_center', n)
                elif any(abs(x) > .001 for x in [*vs[0]['target'], vs[0]['twist']]):
                    unknown.append(n + ' requires viewport coordinate transform review')
            else:
                unknown.append(n + ' viewport center has no independent basis')
            for layer in expect.get('visible', []):
                if (
                    layer not in d.layers
                    or layer.casefold() in {x.casefold() for x in report['off_or_frozen']}
                    or not vs
                    or all(layer.casefold() in {x.casefold() for x in v['hidden']} for v in vs)
                ):
                    issue('layer_not_visible', n + ' ' + layer)
    else:
        unknown.append('layout_scope')
    if job.get('counts'):
        tested.append('counts')
        for kind, n in job['counts'].items():
            if report['types'].get(kind, 0) != n:
                issue('entity_count_mismatch', kind)
    if job.get('labels'):
        tested.append('labels')
        texts = [e.plain_text().replace(' ', '') for e in m.query('MTEXT TEXT')]
        for q in job['labels']:
            if not any(q.replace(' ', '') in v for v in texts):
                issue('missing_model_label', q)
            parts = q.split(maxsplit=1)
            if len(parts) == 2 and re.fullmatch(r'[A-Za-z]+[0-9]+', parts[0]):
                rid = parts[0]
                names = {
                    t.split(maxsplit=1)[1].strip()
                    for e in m.query('MTEXT TEXT')
                    if len((t := e.plain_text().strip()).split(maxsplit=1)) == 2
                    and t.split(maxsplit=1)[0].casefold() == rid.casefold()
                }
                if names and names != {parts[1].strip()}:
                    issue('room_name_conflict', rid)
    if job.get('spans') or 'dimlfac' in job:
        report['factors'] = {}
        for e in m.query('DIMENSION'):
            if e.dxf.dimtype % 16 not in (0, 1):
                continue
            h = e.dxf.handle
            try:
                actual, style = factor(e)
            except (KeyError, AttributeError, ValueError, TypeError):
                unknown.append(h + ' dimension style unreadable')
                continue
            report['factors'][h] = [actual, style]
            expected = job.get('dimlfac', 1)
            if not math.isclose(actual, expected):
                issue('dim_scale_override', h)
            elif not math.isclose(style, expected):
                issue('dim_scale_override', h)
                unknown.append(h + ' dimstyle base differs; entity override matches, inspect new dimensions')
    if job.get('spans'):
        tested.append('spans')
        dims = list(m.query('DIMENSION'))

        def near(a, b):
            return len(b) == 2 and math.hypot(a.x - b[0], a.y - b[1]) < .02

        found = set()
        for r in job['spans']:
            for e in dims:
                if e.dxf.handle in found or e.dxf.layer != r['layer'] or e.dxf.dimtype % 16 not in (0, 1):
                    continue
                a = e.dxf.defpoint2
                b = e.dxf.defpoint3
                if not ((near(a, r['a']) and near(b, r['b'])) or (near(b, r['a']) and near(a, r['b']))):
                    continue
                if abs(e.get_measurement() - r['mm']) > .02 or e.dxf.text not in ('', '<>'):
                    continue
                found.add(e.dxf.handle)
                report.setdefault('span_handles', {})[r['id']] = e.dxf.handle
                break
            else:
                issue('dim_mismatch', r['id'])
    else:
        unknown.append('span_binding')
    if job.get('objects'):
        tested.append('objects')
        for item in job['objects']:
            e = d.entitydb.get(item['handle'])
            if e is None or e.dxftype() != item['type'] or (item.get('layer') and e.dxf.layer != item['layer']):
                issue('entity_mismatch', item['handle'])
    if job.get('bundle'):
        tested.append('bundle')
        from pypdf import PdfReader

        for entry in job['bundle']:
            f = path.parent / entry['file']
            if not f.is_file() or sha(f) != entry['sha256']:
                issue('bundle_mismatch', entry['file'])
                continue
            if f.suffix.lower() == '.pdf':
                pages = PdfReader(f).pages
                if len(pages) != entry['pages']:
                    issue('pdf_page_count', entry['file'])
                if 'paper_mm' in entry:
                    for j, page in enumerate(pages):
                        dims = (page.mediabox.width, page.mediabox.height)
                        if any(abs(float(size) * 25.4 / 72 - x) > 1 for size, x in zip(dims, entry['paper_mm'])):
                            issue('paper_size_mismatch', f.name + ' ' + str(j + 1))
    else:
        unknown.append('issued_bundle')
    if not tested:
        raise ValueError('No executable checks in spec')
    report['status'] = 'review_required' if problems else 'listed_checks_only'
    return report


if __name__ == '__main__':
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument('dxf', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--check', type=Path)
    a = ap.parse_args()
    spec = json.loads(a.check.read_text('utf-8-sig')) if a.check else None
    if a.check and not spec:
        raise ValueError('Empty check specification')
    r = audit(a.dxf, spec)
    with a.out.open('x', encoding='utf8') as f:
        json.dump(r, f, ensure_ascii=False, indent=2)
    print(r['status'], 'model', r['model'], 'issues', len(r['issues']))
    sys.exit(2 if r['issues'] else 0)
