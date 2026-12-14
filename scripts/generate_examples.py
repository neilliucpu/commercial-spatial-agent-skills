#!/usr/bin/env python3
"""Generate clean, reproducible synthetic demos under examples/ using repository scripts."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "examples"
SKILLS_DIR = REPO_ROOT / "skills"


def _load_module(name: str, path: Path, extra_sys_path: Path | None = None):
    if extra_sys_path and str(extra_sys_path) not in sys.path:
        sys.path.insert(0, str(extra_sys_path))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _render_synthetic_interior(width: int = 960, height: int = 540, variant: bool = False) -> Image.Image:
    """Create a procedural commercial interior frame for visual QA demonstrations."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    nx = xx / width
    ny = yy / height

    # Architectural room backdrop: matte ceiling, warm gray back wall, reflective stone floor.
    canvas = np.zeros((height, width, 3), dtype=np.float32)

    # Ceiling gradient (top 28%)
    ceil_mask = ny < 0.28
    canvas[ceil_mask, 0] = 68 + 18 * (1.0 - ny[ceil_mask] / 0.28)
    canvas[ceil_mask, 1] = 71 + 18 * (1.0 - ny[ceil_mask] / 0.28)
    canvas[ceil_mask, 2] = 76 + 19 * (1.0 - ny[ceil_mask] / 0.28)

    # Main wall (28% to 72%)
    wall_mask = (ny >= 0.28) & (ny < 0.72)
    canvas[wall_mask, 0] = 104 - 16 * np.abs(nx[wall_mask] - 0.52)
    canvas[wall_mask, 1] = 101 - 15 * np.abs(nx[wall_mask] - 0.52)
    canvas[wall_mask, 2] = 97 - 14 * np.abs(nx[wall_mask] - 0.52)

    # Floor gradient (bottom 28%)
    floor_mask = ny >= 0.72
    floor_t = (ny[floor_mask] - 0.72) / 0.28
    canvas[floor_mask, 0] = 74 + 22 * (1.0 - floor_t)
    canvas[floor_mask, 1] = 72 + 20 * (1.0 - floor_t)
    canvas[floor_mask, 2] = 70 + 18 * (1.0 - floor_t)

    img = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), mode="RGB")
    draw = ImageDraw.Draw(img)

    # Left daylight window bay
    draw.rectangle([36, 96, 210, 405], fill=(168, 178, 188), outline=(52, 54, 58), width=4)
    draw.line([123, 96, 123, 405], fill=(58, 60, 64), width=5)
    draw.line([36, 250, 210, 250], fill=(58, 60, 64), width=5)

    # Recessed ceiling light cove (left-center)
    draw.rectangle([235, 62, 535, 92], fill=(214, 206, 192), outline=(62, 62, 66), width=2)

    # Protected oak display shelving unit (right side)
    draw.rectangle([575, 165, 890, 412], fill=(122, 96, 72), outline=(74, 56, 40), width=4)
    for y_shelf in (225, 285, 345):
        draw.rectangle([583, y_shelf, 882, y_shelf + 10], fill=(154, 122, 90))
        # Subtle under-shelf warm LED accent
        draw.rectangle([588, y_shelf + 10, 877, y_shelf + 14], fill=(224, 198, 152))
    # Display props on shelves
    draw.rectangle([615, 188, 648, 225], fill=(195, 190, 182))
    draw.rectangle([710, 248, 755, 285], fill=(82, 96, 108))
    draw.rectangle([790, 306, 836, 345], fill=(176, 148, 118))

    # Reception desk / counter foreground
    draw.rectangle([280, 340, 520, 426], fill=(142, 136, 128), outline=(88, 84, 78), width=3)

    if variant:
        # Inject an over-bright neutral ceiling cove hotspot (triggers neutral-rise-cove_origin & changed-tile)
        bloom = Image.new("RGB", (width, height), (0, 0, 0))
        bdraw = ImageDraw.Draw(bloom)
        bdraw.ellipse([215, 36, 555, 132], fill=(175, 176, 178))
        # Also inject a subtle glare wash on the center reception counter
        bdraw.ellipse([270, 310, 480, 390], fill=(58, 58, 60))
        bloom = bloom.filter(ImageFilter.GaussianBlur(14))
        arr = np.asarray(img, dtype=np.float32) + np.asarray(bloom, dtype=np.float32)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")
    else:
        img = img.filter(ImageFilter.GaussianBlur(0.6))

    return img


def _sanitize_paths(obj: object, replacements: list[tuple[str, str]]) -> object:
    if isinstance(obj, dict):
        return {k: _sanitize_paths(v, replacements) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_paths(v, replacements) for v in obj]
    if isinstance(obj, str):
        text = obj.replace("\\", "/")
        for old, new in replacements:
            text = text.replace(old.replace("\\", "/"), new)
        return text
    return obj


def build_visual_gate_demo() -> dict:
    out_dir = EXAMPLES_DIR / "visual-gate-demo"
    out_dir.mkdir(parents=True, exist_ok=True)

    task_scripts = SKILLS_DIR / "task-and-visual-verification" / "scripts"
    visual_gate = _load_module("visual_gate", task_scripts / "visual_gate.py", task_scripts)

    regions = {
        "cove_origin": {"candidate": [0.21, 0.05, 0.59, 0.25]},
        "protected_shelving": {"candidate": [0.59, 0.29, 0.94, 0.77]},
    }
    regions_path = out_dir / "regions.json"
    regions_path.write_text(json.dumps(regions, indent=2) + "\n", encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        base_png = tmp_path / "baseline_render.png"
        cand_png = tmp_path / "candidate_render.png"
        _render_synthetic_interior(variant=False).save(base_png)
        _render_synthetic_interior(variant=True).save(cand_png)

        base_img = visual_gate.display_image(base_png)
        cand_img = visual_gate.display_image(cand_png)
        metrics = visual_gate.inspect_regions(base_img, cand_img, regions)

        marked_path = out_dir / "candidate-marked.png"
        if marked_path.exists():
            marked_path.unlink()
        visual_gate.marked_preview(cand_img, metrics["flags"], marked_path)

        metrics_path = out_dir / "scene-metrics.json"
        metrics_path.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

        ab_target = out_dir / "ab-compare.jpg"
        ps_script = SKILLS_DIR / "render-review-lightweight" / "scripts" / "make_review_image.ps1"
        review_out = tmp_path / "ai_review"
        ps_exe = shutil.which("powershell") or shutil.which("pwsh")
        if ps_exe and os.name == "nt":
            proc = subprocess.run(
                [
                    ps_exe,
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps_script),
                    "-Mode",
                    "compare",
                    "-InputPath",
                    str(base_png),
                    "-ComparePath",
                    str(cand_png),
                    "-OutputDirectory",
                    str(review_out),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout.strip())
            shutil.copyfile(payload["ai_review_image"], ab_target)
        else:
            # Cross-platform fallback when running outside Windows PowerShell
            a = base_img.resize((636, 358), Image.Resampling.LANCZOS)
            b = cand_img.resize((636, 358), Image.Resampling.LANCZOS)
            sheet = Image.new("RGB", (1278, 358), (128, 128, 128))
            sheet.paste(a, (0, 0))
            sheet.paste(b, (642, 0))
            sheet.save(ab_target, format="JPEG", quality=84)

    return {
        "flags": len(metrics["flags"]),
        "cove_delta_e": round(metrics["regions"]["cove_origin"]["mean_delta_e"], 2),
        "shelving_delta_e": round(metrics["regions"]["protected_shelving"]["mean_delta_e"], 2),
        "ab_kb": round(ab_target.stat().st_size / 1000, 1),
        "marked_kb": round(marked_path.stat().st_size / 1000, 1),
    }


def build_preflight_demo() -> dict:
    out_dir = EXAMPLES_DIR / "preflight-report-demo"
    out_dir.mkdir(parents=True, exist_ok=True)

    pre_scripts = SKILLS_DIR / "dcc-model-preflight" / "scripts"
    selftest = _load_module("preflight_selftest", pre_scripts / "selftest.py", pre_scripts)
    evidence_mod = _load_module("preflight_evidence", pre_scripts / "evidence.py", pre_scripts)
    preflight_mod = _load_module("preflight_main", pre_scripts / "preflight.py", pre_scripts)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp) / "fixture"
        # z=22 introduces a 12mm floating gap above shelf (z_top=10), bad=True adds placeholder gray & missing host
        dpi, ap, _ = selftest.fixture(tmp_root, z=22, bad=True)
        report = preflight_mod.scan(evidence_mod.Scene(dpi), auditpath=ap)
        summary = {
            "schema": report["schema"],
            "host": report["host"],
            "native_objects": report["native_objects"],
            "allowed": report["allowed"],
            "open_count": report["open_count"],
            "unchecked_count": report["unchecked_count"],
            "counts": report["counts"],
            "blockers": report["blockers"],
            "issues": report["issues"],
        }
        sanitized = _sanitize_paths(
            summary,
            [
                (str(tmp_root.resolve()), "./synthetic-fixture"),
                (str(tmp_root), "./synthetic-fixture"),
            ],
        )

    out_path = out_dir / "preflight-summary.json"
    out_path.write_text(json.dumps(sanitized, indent=2) + "\n", encoding="utf-8")
    return {
        "allowed": sanitized["allowed"],
        "open_count": sanitized["open_count"],
        "counts": sanitized["counts"],
    }


def build_cad_demo() -> dict:
    out_dir = EXAMPLES_DIR / "cad-audit-demo"
    out_dir.mkdir(parents=True, exist_ok=True)

    options_mod = _load_module("cad_options", SKILLS_DIR / "commercial-cad-options" / "scripts" / "options.py")
    uses_mod = _load_module("cad_uses", SKILLS_DIR / "commercial-cad-room-use" / "scripts" / "uses.py")

    task = json.loads((SKILLS_DIR / "commercial-cad-options" / "references" / "south.json").read_text(encoding="utf-8"))
    options_card = options_mod.decide(task)
    (out_dir / "options-card.json").write_text(json.dumps(options_card, indent=2) + "\n", encoding="utf-8")

    rooms = {
        "rooms": [
            {"id": "R01"},
            {"id": "R02"},
            {"id": "R03"},
            {"id": "R04"},
        ]
    }
    labels = {
        "sha256": "0" * 64,
        "labels": [
            {
                "text": "Reception\n24.0 m2",
                "layout": "Model",
                "room": "R01",
                "candidates": ["R01"],
                "source_handle_path": ["1A2"],
                "layer": "A-AREA-TEXT",
                "xy": [1200, 1500],
            },
            {
                "text": "Conference Room\n32.5 m2",
                "layout": "Model",
                "room": "R02",
                "candidates": ["R02"],
                "source_handle_path": ["1B4"],
                "layer": "A-AREA-TEXT",
                "xy": [5400, 1500],
            },
            {
                "text": "Storage\n8.0 m2",
                "layout": "Model",
                "room": "R03",
                "candidates": ["R03"],
                "source_handle_path": ["1C8"],
                "layer": "A-AREA-TEXT",
                "xy": [8800, 1500],
            },
            {
                "text": "Meeting Room",
                "layout": "Model",
                "room": "R04",
                "candidates": ["R02", "R04"],
                "source_handle_path": ["1D1"],
                "layer": "A-AREA-TEXT",
                "xy": [7200, 2100],
            },
        ],
    }
    inventory = uses_mod.resolve(labels, rooms)
    (out_dir / "room-use-inventory.json").write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
    return {
        "options_action": options_card["action"],
        "rooms_resolved": len(inventory["rooms"]),
        "unassigned": len(inventory["unassigned"]),
    }


def main() -> int:
    visual_summary = build_visual_gate_demo()
    preflight_summary = build_preflight_demo()
    cad_summary = build_cad_demo()
    print(json.dumps({
        "visual_gate_demo": visual_summary,
        "preflight_report_demo": preflight_summary,
        "cad_audit_demo": cad_summary,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
