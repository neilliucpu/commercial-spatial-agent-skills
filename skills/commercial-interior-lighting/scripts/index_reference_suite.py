#!/usr/bin/env python3
"""Index one project suite read-only; optional paginated internal contact sheets.

The index describes files, not whether they are renders/photos/award winners.
Pillow is required. Source images are never rewritten or copied at full size.
"""
from pathlib import Path
import argparse
import hashlib
import json
import re

from PIL import Image, ImageDraw, ImageOps


def natural_key(path):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r'(\d+)', str(path))]


def build_index(source, output, suite_id, *, sheets=False, recursive=False, source_kind='unknown'):
    source, output = Path(source).resolve(), Path(output).resolve()
    if not source.is_dir():
        raise ValueError('Source must be one project directory')
    if output == source or source in output.parents:
        raise ValueError('Output must be outside the source reference directory')
    if output.exists():
        raise FileExistsError('Use a new output directory; existing study is preserved')
    paths = source.rglob('*') if recursive else source.iterdir()
    candidates = [p for p in paths if p.is_file() and p.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff'}]
    metadata = [p for p in candidates if p.name.startswith('._')]
    files = sorted((p for p in candidates if not p.name.startswith('._')), key=natural_key)
    if not files:
        raise ValueError('No supported still images in this project scope')
    records, failures = [], []
    for i, path in enumerate(files, 1):
        try:
            with Image.open(path) as img:
                oriented = ImageOps.exif_transpose(img)
                width, height = oriented.size
                relative = path.relative_to(source).as_posix()
                with path.open('rb') as stream:
                    sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
                view_token = hashlib.sha256(relative.encode('utf-8')).hexdigest()[:12]
                records.append({'id': f'{suite_id}.view.{view_token}', 'ordinal': i, 'path': str(path), 'relativePath': relative, 'size': [width, height], 'format': img.format, 'mode': img.mode, 'sha256': sha256, 'visuallyReviewed': False})
        except (OSError, ValueError) as exc:
            failures.append({'path': str(path), 'error': str(exc)})
    if not records:
        raise ValueError('No images could be decoded')
    output.mkdir(parents=True)
    pages = []
    if sheets:
        for start in range(0, len(records), 16):
            page = Image.new('RGB', (1040, 1120), '#eeeeee')
            draw = ImageDraw.Draw(page)
            for n, record in enumerate(records[start:start + 16]):
                x, y = (n % 4) * 260, (n // 4) * 280
                with Image.open(record['path']) as image:
                    thumb = ImageOps.exif_transpose(image).convert('RGB')
                    thumb.thumbnail((250, 250))
                    page.paste(thumb, (x + (260 - thumb.width)//2, y + (250 - thumb.height)//2))
                draw.text((x + 8, y + 252), f"{record['ordinal']:03d} - {record['id'].rsplit('.', 1)[-1]}", fill='#222222')
            target = output / f'contact-{start//16 + 1:02d}.jpg'
            page.save(target, quality=90)
            pages.append(str(target))
    result = {'schemaVersion': 1, 'suiteId': suite_id, 'sourceDirectory': str(source), 'sourceKindDeclared': source_kind, 'sourceKindVerified': False, 'scanScope': 'recursive' if recursive else 'direct_files_only', 'imageCount': len(records), 'excludedAppleDoubleMetadataFiles': len(metadata), 'images': records, 'decodeFailures': failures, 'contactSheets': pages, 'reviewStatus': 'indexed_not_visually_accepted', 'limitations': ['A directory is a candidate project grouping, not proof that every image is the same project/time.', 'File metadata and contact sheets do not prove visual quality, render engine, award status or lighting parameters.', 'Contact sheets are inspection derivatives; original image bytes remain at the listed paths.']}
    with (output / 'suite-index.json').open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', help='One project suite directory')
    parser.add_argument('output', help='New study directory outside the source')
    parser.add_argument('--suite-id', required=True)
    parser.add_argument('--sheets', action='store_true')
    parser.add_argument('--recursive', action='store_true', help='Only if nested folders belong to the same suite')
    parser.add_argument('--source-kind', choices=['unknown', 'render', 'photograph', 'mixed'], default='unknown')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', args.suite_id):
        parser.error('--suite-id must contain only letters, digits, underscore, dot or hyphen')
    try:
        result = build_index(args.source, args.output, args.suite_id, sheets=args.sheets, recursive=args.recursive, source_kind=args.source_kind)
    except (OSError, ValueError) as exc:
        parser.exit(2, f'{exc}\n')
    print(f"Indexed {result['imageCount']} images; {len(result['decodeFailures'])} decode failures; visual review pending.")


if __name__ == '__main__':
    main()
