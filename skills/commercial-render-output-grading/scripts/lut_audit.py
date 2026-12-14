#!/usr/bin/env python3
"""Read-only audit of .cube LUT files; no libraries or renderer API required."""
from pathlib import Path
import argparse
import hashlib
import json
import math
import sys


def analyze(path):
    info = {"path": str(path), "status": "ok", "lut_type": None, "size": None,
            "rows": 0, "expected_rows": None, "domain_min": None, "domain_max": None,
            "input_colorspace": "unknown - .cube data does not establish intended encoding"}
    sha = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                sha.update(chunk)
        info["sha256"] = sha.hexdigest()
        with path.open("r", encoding="utf-8-sig") as handle:
            seen_data = False
            for line_number, raw in enumerate(handle, 1):
                stripped = raw.split('#', 1)[0].strip()
                if not stripped:
                    continue
                parts = stripped.split()
                key = parts[0].upper()
                if key == "TITLE" and not seen_data:
                    info["title"] = stripped[len(parts[0]):].strip().strip('"')
                    continue
                if key in ("LUT_3D_SIZE", "LUT_1D_SIZE"):
                    if seen_data or info["lut_type"] is not None or len(parts) != 2:
                        raise ValueError(f"line {line_number}: duplicate or misplaced size")
                    info["lut_type"] = "3D" if key == "LUT_3D_SIZE" else "1D"
                    info["size"] = int(parts[1])
                    if not 2 <= info["size"] <= 256:
                        raise ValueError(f"line {line_number}: unexpected LUT size")
                    info["expected_rows"] = info["size"] ** (3 if info["lut_type"] == "3D" else 1)
                    continue
                if key in ("DOMAIN_MIN", "DOMAIN_MAX"):
                    if seen_data or len(parts) != 4:
                        raise ValueError(f"line {line_number}: invalid domain")
                    vals = [float(v) for v in parts[1:]]
                    if not all(math.isfinite(v) for v in vals):
                        raise ValueError(f"line {line_number}: non-finite domain")
                    info[key.lower()] = vals
                    continue
                if info["lut_type"] is None:
                    raise ValueError(f"line {line_number}: unknown header or missing LUT size: {parts[0]}")
                if len(parts) != 3:
                    raise ValueError(f"line {line_number}: expected three numeric components")
                values = [float(v) for v in parts]
                if not all(math.isfinite(v) for v in values):
                    raise ValueError(f"line {line_number}: non-finite LUT value")
                seen_data = True
                info["rows"] += 1
                if info["rows"] > info["expected_rows"]:
                    raise ValueError(f"line {line_number}: too many rows")
        if info["lut_type"] is None or info["rows"] != info["expected_rows"]:
            raise ValueError(f"data row count {info['rows']} differs from expected {info['expected_rows']}")
        if info["domain_min"] and info["domain_max"]:
            if any(a >= b for a, b in zip(info["domain_min"], info["domain_max"])):
                raise ValueError("invalid LUT domain min/max")
    except (OSError, ValueError, UnicodeError) as exc:
        info["status"] = "invalid"
        info["error"] = str(exc)
    return info


def main():
    parser = argparse.ArgumentParser(description="Read-only structural audit of .cube LUT library")
    parser.add_argument("library", type=Path, help="Existing LUT folder or one .cube file")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON index output path (not inside source LUTs)")
    args = parser.parse_args()
    source = args.library.expanduser().resolve()
    if not source.exists():
        parser.error(f"Not found: {source}")
    paths = [source] if source.is_file() else sorted(p for p in source.rglob("*") if p.is_file() and p.suffix.lower() == ".cube")
    results = [analyze(p) for p in paths if p.suffix.lower() == ".cube"]
    output = {"root": str(source), "file_count": len(results), "valid": sum(x["status"] == "ok" for x in results), "files": results}
    content = json.dumps(output, ensure_ascii=False, indent=2)
    if args.out:
        out = args.out.expanduser().resolve()
        if out == source or (source.is_dir() and out.is_relative_to(source)):
            parser.error("Write index outside source LUT library")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content + "\n", encoding="utf-8")
        print(f"Wrote index: {out}")
    else:
        print(content)
    return 0 if output["valid"] == output["file_count"] else 2

if __name__ == "__main__":
    sys.exit(main())
