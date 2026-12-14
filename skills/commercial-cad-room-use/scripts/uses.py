"""Bind room purpose on the *draft*, independent of property coordinates.
Only unambiguous room labels imply use. Keep provenance, even for ignored model clues.
"""
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata


def load(p):
    return json.loads(Path(p).read_text('utf-8-sig'))


def clean(s):
    return re.sub(r'[\s_-]+', '', unicodedata.normalize('NFKC', s)).casefold()


NAMES = {
    'storage': ['storage', 'storeroom', 'storage_room', 'utility', 'utility_room', 'supply', 'warehouse'],
    'office': ['office', 'private_office', 'single_office', 'manager_office'],
    'classroom': ['classroom', 'group_room', 'team_room', 'study_room'],
    'consultation': ['consultation', 'consult_room', 'consulting_room'],
    'meeting': ['meeting', 'meeting_room', 'conference', 'conference_room'],
    'pantry': ['pantry', 'break_room', 'tea_room', 'breakroom'],
    'bar': ['bar', 'water_bar', 'beverage_bar', 'coffee_bar'],
    'reception': ['reception', 'front_desk', 'lobby', 'reception_area'],
    'restroom': ['restroom', 'wc', 'toilet', 'lavatory', 'washroom'],
    'fitting': ['fitting_room', 'changing_room', 'dressing_room'],
    'equipment': ['equipment_room', 'mechanical_room', 'plant_room'],
    'electrical_riser': ['electrical_riser', 'hv_riser', 'power_shaft'],
    'elv_riser': ['elv_riser', 'low_voltage_riser', 'telecom_riser', 'data_shaft'],
    'treatment': ['treatment_room', 'beauty_room', 'care_room', 'spa_room'],
    'showroom': ['showroom', 'exhibition', 'gallery', 'display_hall'],
    'corridor': ['corridor', 'hallway', 'aisle', 'passage'],
    'training': ['training_room', 'training_hall', 'seminar_room'],
}


def purpose(text, aliases):
    parts = [v for v in text.splitlines() if v.strip()]
    if not parts:
        return None
    if any(not re.fullmatch(r'\s*[\d.]+\s*(?:m²|m2|sqm|sqft)\s*', x, re.I) for x in parts[1:]):
        return None
    s = clean(parts[0])
    if s in aliases:
        return aliases[s]
    return aliases.get(re.sub(r'\(?\d+\)?$', '', s))


def resolve(data, rooms):
    if not rooms.get('rooms'):
        raise ValueError('Missing draft room list; locate rooms from raw text inventory first')
    if not data.get('sha256'):
        raise ValueError('Missing source drawing SHA-256')
    aliases = {clean(v): k for k, a in NAMES.items() for v in a}
    aliases.update({clean(k): v for k, v in rooms.get('aliases', {}).items()})
    byid = {r['id']: r for r in rooms['rooms']}
    if len(byid) != len(rooms['rooms']):
        raise ValueError('Duplicate room ID; use unique IDs across floors')
    evidence = {i: [] for i in byid}
    unassigned = []
    notes = []
    ambiguous = set()
    for label in data['labels']:
        p = purpose(label['text'], aliases)
        item = dict(text=label['text'], use=p, path=label['source_handle_path'], layer=label['layer'], xy=label['xy'])
        k = label.get('room')
        if not p:
            notes.append(item)
            continue
        if label['layout'] != 'Model' or k not in byid or label.get('candidates') != [k]:
            unassigned.append(dict(item, candidates=label.get('candidates', [])))
            if label['layout'] == 'Model':
                ambiguous.update(label.get('candidates', []))
        else:
            evidence[k].append(item)
    result = []
    for k, r in byid.items():
        records = evidence[k]
        names = {i['use'] for i in records}
        if r.get('user_use') and r.get('user_record'):
            use = r['user_use']
            source = 'user'
        elif k in ambiguous or len(names) > 1:
            use = None
            source = 'review_conflict'
        elif names:
            use = next(iter(names))
            source = 'draft_text'
        elif r.get('draft_use') and r.get('draft_record'):
            use = r['draft_use']
            source = 'draft_record'
        else:
            use = None
            source = 'unresolved'
        if use:
            use = purpose(use, aliases) or use
        if source == 'draft_text' and r.get('draft_use') and (purpose(r['draft_use'], aliases) or r['draft_use']) != use:
            use = None
            source = 'review_conflict'
        action = (
            'Confirm room purpose before laying out'
            if not use
            else 'Preserve utility function; do not add seating from adjacent rooms'
            if use in ('storage', 'equipment', 'electrical_riser', 'elv_riser', 'corridor', 'restroom')
            else 'Preserve room purpose; optimize geometry'
        )
        result.append(dict(
            id=k,
            use=use,
            source=source,
            action=action,
            records=records,
            user_record=r.get('user_record'),
            draft_record=r.get('draft_record'),
            model_hint=r.get('model_hint'),
            requested_use=r.get('draft_use'),
        ))
    return dict(
        draft_sha256=data['sha256'],
        rooms=result,
        unassigned=unassigned,
        notes=notes,
        manual=data.get('manual_review', []),
    )


def main():
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument('drawing', type=Path, help='Unstripped draft DXF or read_labels JSON')
    ap.add_argument('rooms', type=Path)
    ap.add_argument('out', type=Path)
    a = ap.parse_args()
    cfg = load(a.rooms)
    if a.drawing.suffix.lower() == '.dxf':
        if any('source_box' in r and r['source_box'] != r.get('box') and 'polygon' not in r for r in cfg['rooms']):
            raise ValueError('Match text against original draft boundaries, not proposed revised boundaries')
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'commercial-cad-plan/scripts'))
        from read_labels import collect

        data = collect(a.drawing, cfg['rooms'])
    else:
        data = load(a.drawing)
    if cfg.get('draft_sha256') and data['sha256'] != cfg['draft_sha256']:
        raise ValueError('Draft drawing SHA-256 mismatch')
    r = resolve(data, cfg)
    r['rooms_sha256'] = hashlib.sha256(a.rooms.read_bytes()).hexdigest()
    with a.out.open('x', encoding='utf8') as fp:
        json.dump(r, fp, ensure_ascii=False, indent=2)
    print('rooms', len(r['rooms']), 'unresolved', sum(not x['use'] for x in r['rooms']), 'unassigned', len(r['unassigned']))


if __name__ == '__main__':
    main()
