"""Read the unfiltered original design drawing, before stripping to a building shell.
Optional JSON rooms accept id plus polygon or xmin,ymin,xmax,ymax box in model WCS mm.
"""
from pathlib import Path
import hashlib
import json
import sys

import ezdxf
from ezdxf.math import Vec2, is_point_in_polygon_2d


def collect(source, room_rows):
    d = ezdxf.readfile(source)
    rooms = {}
    for r in room_rows:
        if 'polygon' in r:
            pts = r['polygon']
        else:
            x, y, X, Y = r['box']
            pts = [(x, y), (X, y), (X, Y), (x, Y)]
        if r['id'] in rooms:
            raise ValueError('Duplicate room ID')
        rooms[r['id']] = list(map(Vec2, pts))
    result = []
    review = []
    empty = 0

    def visit(e, layout, parents):
        nonlocal empty
        kind = e.dxftype()
        where = (
            e.dxf.get('handle')
            or getattr(getattr(e, 'origin_of_copy', None), 'dxf', None) and e.origin_of_copy.dxf.handle
            or '?'
        )
        path = parents + [str(where)]
        if kind == 'INSERT':
            if len(path) > 12:
                review.append([path, 'nesting'])
                return
            block = e.block()
            if block is None or block.block.is_xref:
                review.append([path, 'external block'])
                return

            def skipped(item, reason):
                review.append([path + [item.dxf.handle], reason])

            for obj in e.multi_insert() if e.mcount > 1 else [e]:
                for a in obj.attribs:
                    visit(a, layout, path)
                for a in obj.virtual_entities(skipped_entity_callback=skipped):
                    visit(a, layout, path)
            return
        if kind in ['LEADER', 'MULTILEADER', 'MLEADER', 'ACAD_PROXY_ENTITY', 'ACAD_TABLE', 'PDFUNDERLAY', 'IMAGE']:
            review.append([path, kind])
            return
        if kind not in ('MTEXT', 'TEXT', 'ATTRIB'):
            return
        text = e.plain_text().strip()
        if not text:
            empty += 1
            return
        pos = e.dxf.insert if kind == 'MTEXT' else e.ocs().to_wcs(e.get_placement()[1])
        candidates = []
        boundary = []
        if layout == 'Model':
            for k, poly in rooms.items():
                c = is_point_in_polygon_2d(Vec2(pos), poly, abs_tol=.01)
                if c >= 0:
                    candidates.append(k)
                if c == 0:
                    boundary.append(k)
        result.append(dict(
            source_handle_path=path,
            layout=layout,
            kind=kind,
            layer=e.dxf.layer,
            text=text,
            xy=[pos.x, pos.y],
            candidates=candidates,
            room=candidates[0] if len(candidates) == 1 and not boundary else None,
        ))

    for layout in d.layouts:
        for e in layout:
            visit(e, layout.name, [])
    return dict(
        sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        units=d.header['$INSUNITS'],
        labels=result,
        manual_review=review,
        empty_fields=empty,
        note='Text insertion points provide candidate rooms; verify text content, boundaries, and leaders before assigning use. Paper space, xrefs, proxy entities, and images must not be located by model coordinates.',
    )


if __name__ == '__main__':
    src, out = map(Path, sys.argv[1:3])
    rooms = json.loads(Path(sys.argv[3]).read_text('utf-8-sig'))['rooms'] if len(sys.argv) > 3 else []
    record = collect(src, rooms)
    with out.open('x', encoding='utf8') as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    print('labels', len(record['labels']), 'review', len(record['manual_review']))
