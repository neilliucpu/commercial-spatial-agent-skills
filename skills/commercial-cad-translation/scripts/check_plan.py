"""Check visible plan geometry in a native-cold DXF against a project manifest.

Dimension rows have p1, p2, mm, label. Portals have jamb_x, door_y, glass_y,
glass_layer, wall_layers and label. Fixtures have box and label, plus optional
layer or any_geometry. A scale is never inferred from renderings.
"""
import argparse
from collections import Counter
import json
from math import cos, radians, sin
from pathlib import Path

import ezdxf
from ezdxf import bbox


def points_close(a, b, tolerance):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def meets_box(inner, outer, tolerance):
    return (
        outer[0] - tolerance <= inner[0] <= inner[2] <= outer[2] + tolerance
        and outer[1] - tolerance <= inner[1] <= inner[3] <= outer[3] + tolerance
    )


def matches_line(actual, p, q, tolerance):
    a, b = actual
    return (
        (points_close(a, p, tolerance) and points_close(b, q, tolerance))
        or (points_close(a, q, tolerance) and points_close(b, p, tolerance))
    )


def assign_unique(candidates):
    """Find a one-to-one handle assignment, trying tighter footprints first."""
    owner = {}

    def place(row, seen):
        for handle in candidates[row]:
            if handle in seen:
                continue
            seen.add(handle)
            if handle not in owner or place(owner[handle], seen):
                owner[handle] = row
                return True
        return False

    for i in sorted(range(len(candidates)), key=lambda j: len(candidates[j])):
        place(i, set())
    return {row: handle for handle, row in owner.items()}


def file_checks(dxf_path, spec):
    groups = ('dimension_chains', 'portals', 'fixtures')
    if (
        not isinstance(spec, dict)
        or not any(spec.get(g) for g in groups)
        or any(not isinstance(spec.get(g, []), list) for g in groups)
    ):
        return {
            'file': str(dxf_path),
            'count_passed': {},
            'issues': [('manifest', 'scope', 'empty or invalid check list')],
        }
    document = ezdxf.readfile(dxf_path)
    model = document.modelspace()
    tolerance = spec.get('cad_tolerance_mm', .05)
    lines = {}
    for entity in model.query('LINE'):
        lines.setdefault(entity.dxf.layer, []).append((entity.dxf.start.xy, entity.dxf.end.xy))
    dimensions = list(model.query('DIMENSION'))
    by_layer = {}
    for entity in model.query('LWPOLYLINE LINE ARC INSERT'):
        by_layer.setdefault(entity.dxf.layer, []).append(entity)
    problems = []
    passes = Counter()
    for group, count in spec.get('expected_counts', {}).items():
        if group not in groups or len(spec.get(group, [])) != count:
            problems.append(('manifest', group, 'scope differs from required count'))

    for chain in spec.get('dimension_chains', []):
        if abs(sum(row['mm'] for row in chain['segments']) - chain['total']['mm']) > tolerance:
            problems.append(('dimension chain', chain['total']['label'], 'manifest numbers do not close'))
        for row in [chain['total'], *chain['segments'], *chain.get('secondary', [])]:
            matched = []
            for dim in dimensions:
                a = dim.dxf.get('defpoint2', None)
                b = dim.dxf.get('defpoint3', None)
                if a is None or b is None or not matches_line((a.xy, b.xy), row['p1'], row['p2'], tolerance):
                    continue
                angle = radians(dim.dxf.get('angle', 0))
                actual = abs((b.x - a.x) * cos(angle) + (b.y - a.y) * sin(angle))
                native_text = dim.dxf.get('text', '<>').strip()
                has_real_value = native_text in ('', '<>') or '<>' in native_text
                if has_real_value and abs(actual - row['mm']) <= tolerance:
                    matched.append(dim.dxf.handle)
            if not matched:
                problems.append(('dimension', row['label'], 'missing native measured span'))
            else:
                passes['measured dimensions'] += 1

    for portal in spec.get('portals', []):
        xmin, xmax = portal['jamb_x']
        low, high = portal['door_y']
        glass_start, glass_end = portal['glass_y']
        glass = lines.get(portal['glass_layer'], [])
        drawn = [
            s
            for s in glass
            if abs(s[0].x - s[1].x) <= tolerance
            and xmin <= s[0].x <= xmax
            and matches_line(s, (s[0].x, glass_start), (s[0].x, glass_end), tolerance)
        ]
        leaks = [
            s
            for layer in portal['wall_layers']
            for s in lines.get(layer, [])
            if abs(s[0].x - s[1].x) <= tolerance
            and xmin - tolerance <= s[0].x <= xmax + tolerance
            and min(high, max(s[0].y, s[1].y)) - max(low, min(s[0].y, s[1].y)) > tolerance
        ]
        distinct_edges = any(abs(a[0].x - b[0].x) > tolerance for a in drawn for b in drawn)
        if abs(high - glass_start) > tolerance or not distinct_edges or leaks:
            problems.append(('portal', portal['label'], f'{len(drawn)} matching glass edges; {len(leaks)} lines through the opening'))
        else:
            passes['door and fixed-glass connections'] += 1

    footprints = {}
    for layer in {r.get('layer', '') for r in spec.get('fixtures', [])}:
        entities = by_layer.get(layer, []) if layer else [e for group in by_layer.values() for e in group]
        entries = []
        for e in entities:
            if e.dxftype() not in ('LWPOLYLINE', 'INSERT'):
                continue
            limits = bbox.extents([e], fast=True)
            if limits.has_data:
                entries.append((e.dxf.handle, (limits.extmin.x, limits.extmin.y, limits.extmax.x, limits.extmax.y)))
        footprints[layer] = entries
    rows = spec.get('fixtures', [])
    choices = []
    for fixture in rows:
        candidates = footprints[fixture.get('layer', '')]
        compar = meets_box if fixture.get('any_geometry') else points_close
        choices.append([h for h, found in candidates if compar(found, fixture['box'], tolerance)])
    matched_handles = assign_unique(choices)
    for i, fixture in enumerate(rows):
        if i in matched_handles:
            passes['fixture footprints'] += 1
        else:
            reason = 'no separate entity for this footprint' if choices[i] else 'footprint absent'
            problems.append(('furniture', fixture['label'], reason))
    return {'file': str(dxf_path), 'count_passed': dict(passes), 'issues': problems}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dxf', type=Path)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--out', type=Path)
    opts = parser.parse_args()
    result = file_checks(opts.dxf, json.loads(opts.manifest.read_text(encoding='utf8')))
    content = json.dumps(result, ensure_ascii=False, indent=2)
    if opts.out:
        opts.out.write_text(content + '\n', encoding='utf8')
    else:
        print(content)
    return int(bool(result['issues']))


if __name__ == '__main__':
    raise SystemExit(main())
