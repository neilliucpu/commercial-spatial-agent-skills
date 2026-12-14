"""Screen material candidates and paired renders for aesthetic equivalence."""

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from measure_pair import read_srgb


def srgb_to_lab_and_y(rgb_uint8):
    """Convert uint8 sRGB array (..., 3) to linear Y and CIE L*a*b* (D65)."""
    rgb = rgb_uint8.astype(np.float64) / 255.0
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    xyz = lin @ np.array([
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ]).T
    xyz_norm = xyz / np.array([0.95047, 1.0, 1.08883])
    d = 6.0 / 29.0
    f = np.where(xyz_norm > d ** 3, np.cbrt(xyz_norm), xyz_norm / (3.0 * d * d) + 4.0 / 29.0)
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return xyz[..., 1], L, a, b


def crop_box(img, box):
    """Crop normalized [x0, y0, x1, y1] rectangle from HxWx3 array."""
    h, w = img.shape[:2]
    if len(box) != 4 or not (
        0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1
    ):
        raise ValueError("Region coordinates must be four [0, 1] values ordered [x0, y0, x1, y1].")
    x0, y0, x1, y1 = np.rint(np.array(box) * [w, h, w, h]).astype(int)
    x0, y0 = min(x0, w - 1), min(y0, h - 1)
    return img[y0:max(y0 + 1, y1), x0:max(x0 + 1, x1)]


def detect_crude_imitation(patch_rgb, ref_patch_rgb=None, *, expected_directional_pattern=False):
    """Flag dominant bands and record appearance deviations separately."""
    Y, L, a, b = srgb_to_lab_and_y(patch_rgb)
    anisotropy, band_dominance, axis = directional_metrics(L)
    y10, y90 = np.percentile(Y, [10, 90])
    p90_p10 = float(y90 / max(y10, 1e-6))
    l_std = float(np.std(L))
    l_med = float(np.median(L))
    a_med = float(np.median(a))
    b_med = float(np.median(b))

    reasons = []
    appearance_deviations = []
    band_limit = 6.8
    anisotropy_limit = 1.55

    if ref_patch_rgb is not None:
        ref_Y, ref_L, ref_a, ref_b = srgb_to_lab_and_y(ref_patch_rgb)
        ref_anisotropy, ref_bands, ref_axis = directional_metrics(ref_L)
        if axis == ref_axis:
            band_limit = max(band_limit, ref_bands)
            anisotropy_limit = max(anisotropy_limit, ref_anisotropy)
        ref_l_med = float(np.median(ref_L))
        ref_a_med = float(np.median(ref_a))
        ref_b_med = float(np.median(ref_b))
        delta_l = l_med - ref_l_med
        chroma_dist = float(np.hypot(a_med - ref_a_med, b_med - ref_b_med))
        if delta_l < -8.0:
            appearance_deviations.append(f"Sample region too dark (L* {l_med:.1f} vs reference {ref_l_med:.1f})")
        if chroma_dist > 8.5:
            appearance_deviations.append(f"Sample region chroma shift delta_a*b* {chroma_dist:.1f} (a*={a_med:.1f}, b*={b_med:.1f})")
        ref_y10, ref_y90 = np.percentile(ref_Y, [10, 90])
        ref_contrast = ref_y90 / max(ref_y10, 1e-6)
        if p90_p10 < 1.04 and l_std < 0.8 and ref_contrast > 1.08:
            appearance_deviations.append(f"Surface detail overly flat (P90/P10={p90_p10:.2f} vs reference {ref_contrast:.2f})")
        if p90_p10 > max(2.60, ref_contrast * 1.5):
            appearance_deviations.append(f"Contrast far stronger than reference (P90/P10={p90_p10:.2f}; inspect texture and shadows)")

    if not expected_directional_pattern and band_dominance > band_limit and anisotropy > anisotropy_limit:
        reasons.append(f"Suspect 1D banding (band dominance {band_dominance:.2f}, gradient anisotropy {anisotropy:.2f})")

    return {
        "veto": bool(reasons),
        "reasons": reasons,
        "appearance_deviations": appearance_deviations,
        "metrics": {
            "L_median": round(l_med, 2),
            "a_median": round(a_med, 2),
            "b_median": round(b_med, 2),
            "L_std": round(l_std, 2),
            "P90_P10": round(p90_p10, 3),
            "gradient_anisotropy": round(anisotropy, 3),
            "band_dominance": round(band_dominance, 3),
        },
    }


def directional_metrics(L):
    gx = float(np.abs(np.diff(L, axis=1)).mean()) if L.shape[1] > 2 else 1e-6
    gy = float(np.abs(np.diff(L, axis=0)).mean()) if L.shape[0] > 2 else 1e-6
    row_std = float(np.std(L.mean(axis=1)))
    col_std = float(np.std(L.mean(axis=0)))
    anisotropy = max(gy / max(gx, 1e-6), gx / max(gy, 1e-6))
    band_dominance = max(row_std / max(col_std, 1e-4), col_std / max(row_std, 1e-4))
    return anisotropy, band_dominance, "row" if row_std >= col_std else "column"


def evaluate_spatial_aesthetics(reference_path, render_path, spec):
    """Evaluate a render under 'aesthetic_equivalent' rules:
    Does the target surface harmonize with walls/ceiling/hero objects and achieve
    overall beauty comparable to the reference, even if the pattern differs?
    """
    ref_img, _ = read_srgb(reference_path)
    ren_img, _ = read_srgb(render_path)

    target_key = spec["target_region"]
    regions = spec["regions"]

    ref_boxes = {k: crop_box(ref_img, v["reference"]) for k, v in regions.items()}
    ren_boxes = {k: crop_box(ren_img, v["render"]) for k, v in regions.items()}

    directional = spec.get("expected_directional_pattern", False)
    if not isinstance(directional, bool):
        raise ValueError("expected_directional_pattern must be a boolean.")
    crude_check = detect_crude_imitation(
        ren_boxes[target_key], ref_boxes[target_key], expected_directional_pattern=directional
    )

    # Extract region medians
    stats = {"reference": {}, "render": {}}
    for role, boxes in (("reference", ref_boxes), ("render", ren_boxes)):
        for k, patch in boxes.items():
            Y, L, a, b = srgb_to_lab_and_y(patch)
            y10, y50, y90 = np.percentile(Y, [10, 50, 90])
            stats[role][k] = {
                "L": float(np.median(L)),
                "a": float(np.median(a)),
                "b": float(np.median(b)),
                "Y": float(y50),
                "P90_P10": float(y90 / max(y10, 1e-6)),
            }

    ref_t = stats["reference"][target_key]
    ren_t = stats["render"][target_key]

    # 1. Envelope Tonal Hierarchy Score (0-100)
    # Check relation between target (e.g. floor) and wall / hero / ceiling
    tonal_penalties = 0.0
    l_delta = ren_t["L"] - ref_t["L"]
    tonal_penalties += (
        abs(l_delta) * 1.5
        + max(0.0, -l_delta - 4.0) * 4.0
        + max(0.0, l_delta - 6.0) * 2.5
    )

    neighbour_penalties = []
    for neighbour in ("wall", "ceiling"):
        if neighbour == target_key or neighbour not in regions:
            continue
        ref_gap = ref_t["L"] - stats["reference"][neighbour]["L"]
        ren_gap = ren_t["L"] - stats["render"][neighbour]["L"]
        neighbour_penalties.append(max(0.0, abs(ren_gap - ref_gap) - 3.5) * 3.0)
    if neighbour_penalties:
        tonal_penalties += sum(neighbour_penalties) / len(neighbour_penalties)

    tonal_score = float(np.clip(100.0 - tonal_penalties, 0.0, 100.0))

    # 2. Chromatic Harmony Score (0-100)
    # Compare the target palette in the actual reference.
    ab_dist = float(np.hypot(ren_t["a"] - ref_t["a"], ren_t["b"] - ref_t["b"]))
    chroma_penalty = max(0.0, ab_dist - 1.5) * 6.5
    chromatic_score = float(np.clip(100.0 - chroma_penalty, 0.0, 100.0))

    # 3. Surface Refinement & Natural Texture Score (0-100)
    p_ratio = ren_t["P90_P10"]
    ref_p_ratio = ref_t["P90_P10"]
    tex_penalty = abs(p_ratio - ref_p_ratio) * 28.0
    if crude_check["veto"]:
        tex_penalty += 35.0
    refinement_score = float(np.clip(100.0 - tex_penalty, 0.0, 100.0))

    # 4. Whole-Frame Parity Score (0-100)
    _, ref_all_L, _, _ = srgb_to_lab_and_y(ref_img[::4, ::4])
    _, ren_all_L, _, _ = srgb_to_lab_and_y(ren_img[::4, ::4])
    ref_pcts = np.percentile(ref_all_L, [10, 25, 50, 75, 90])
    ren_pcts = np.percentile(ren_all_L, [10, 25, 50, 75, 90])
    curve_mae = float(np.mean(np.abs(ren_pcts - ref_pcts)))
    parity_score = float(np.clip(100.0 - max(0.0, curve_mae - 1.5) * 6.0, 0.0, 100.0))

    holistic_score = round(
        0.35 * tonal_score + 0.30 * chromatic_score + 0.20 * refinement_score + 0.15 * parity_score,
        2,
    )
    findings = crude_check["reasons"] + crude_check["appearance_deviations"]
    passed = holistic_score >= 78.0 and not findings

    return {
        "match_mode": "aesthetic_equivalent",
        "target_region": target_key,
        "passed": passed,
        "holistic_score": holistic_score,
        "subscores": {
            "tonal_hierarchy": round(tonal_score, 2),
            "chromatic_harmony": round(chromatic_score, 2),
            "surface_refinement": round(refinement_score, 2),
            "global_frame_parity": round(parity_score, 2),
        },
        "crude_imitation_check": crude_check,
        "expected_directional_pattern": directional,
        "region_stats": stats,
        "recommendation": (
            "Quantitative screening passed; verify surfaces and full scene on native same-camera render."
            if passed else
            "Quantitative screening requires review: " + ("; ".join(findings) or "Check tonal hierarchy, hue harmony, surface refinement, and full-frame parity.")
        ),
    }


def evaluate_texture_candidates(
    reference_patch_img, ref_box, candidate_paths, *, target_contrast=None, expected_directional_pattern=False
):
    """Screen base color maps, optionally against a measured base color contrast."""
    if target_contrast is not None and (not math.isfinite(target_contrast) or target_contrast < 1):
        raise ValueError("target_contrast must be a finite P90/P10 ratio >= 1.")
    ref_img, _ = read_srgb(reference_patch_img)
    ref_patch = crop_box(ref_img, ref_box)
    ref_Y, ref_L, ref_a, ref_b = srgb_to_lab_and_y(ref_patch)
    ref_l_med, ref_a_med, ref_b_med = float(np.median(ref_L)), float(np.median(ref_a)), float(np.median(ref_b))
    ref_p90_p10 = float(np.percentile(ref_Y, 90) / max(np.percentile(ref_Y, 10), 1e-6))

    ranked = []
    for path_str in candidate_paths:
        p = Path(path_str)
        img, _ = read_srgb(p)
        sample = Image.fromarray(img)
        sample.thumbnail((256, 256), Image.Resampling.BILINEAR)
        crude = detect_crude_imitation(
            np.asarray(sample), expected_directional_pattern=expected_directional_pattern
        )
        m = crude["metrics"]
        p_diff = abs(m["P90_P10"] - target_contrast) if target_contrast is not None else 0.0
        aniso_penalty = 50.0 if crude["veto"] else 0.0
        grain_score = float(np.clip(100.0 - p_diff * 120.0 - aniso_penalty, 0.0, 100.0))
        ranked.append({
            "texture": str(p),
            "name": p.name,
            "natural_grain_score": round(grain_score, 2),
            "crude_stripe_or_blotch_veto": crude["veto"],
            "veto_reasons": crude["reasons"],
            "metrics": m,
        })
    ranked.sort(key=lambda x: (not x["crude_stripe_or_blotch_veto"], x["natural_grain_score"]), reverse=True)
    return {
        "basecolor_target_contrast": target_contrast,
        "reference_target": {
            "L_median": round(ref_l_med, 2),
            "a_median": round(ref_a_med, 2),
            "b_median": round(ref_b_med, 2),
            "P90_P10": round(ref_p90_p10, 3),
        },
        "ranked_candidates": ranked,
    }


def file_identity(path):
    digest = hashlib.sha256()
    with path.open("rb") as data:
        for chunk in iter(lambda: data.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"path": str(path.resolve()), "sha256": digest.hexdigest()}


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_eval = sub.add_parser("evaluate", help="Evaluate render vs reference under aesthetic equivalence rules")
    p_eval.add_argument("reference", type=Path)
    p_eval.add_argument("render", type=Path)
    p_eval.add_argument("spec", type=Path, help="JSON with target_region and regions boxes")
    p_eval.add_argument("--texture", type=Path, help="Optional base color map verified as active in the rendered scene")
    p_eval.add_argument("--out", type=Path)

    p_tex = sub.add_parser("rank-textures", help="Rank candidate texture maps for natural aesthetic quality")
    p_tex.add_argument("reference", type=Path)
    p_tex.add_argument("box", type=str, help="Normalized x0,y0,x1,y1 on reference")
    p_tex.add_argument("candidates", nargs="+")
    p_tex.add_argument("--target-contrast", type=float, help="Expected P90/P10 from comparable unlit base color")
    p_tex.add_argument("--expected-directional-pattern", action="store_true", help="Project specifies intentional bands or directional grain")
    p_tex.add_argument("--out", type=Path)

    args = parser.parse_args()
    if args.cmd == "evaluate":
        inputs = {"reference": args.reference, "render": args.render, "roi": args.spec}
        if args.texture:
            inputs["texture"] = args.texture
        if args.out and any(args.out.resolve() == file.resolve() for file in inputs.values()):
            parser.error("Output report must use a different path from the input files.")
        identities = {key: file_identity(file) for key, file in inputs.items()}
        spec_data = json.loads(args.spec.read_text(encoding="utf-8-sig"))
        res = evaluate_spatial_aesthetics(args.reference, args.render, spec_data)
        if identities != {key: file_identity(file) for key, file in inputs.items()}:
            parser.error("Input files changed during evaluation; please re-run against the current files.")
        res["inputs"] = identities
    else:
        if args.out and any(args.out.resolve() == Path(p).resolve() for p in (args.reference, *args.candidates)):
            parser.error("Output report must use a different path from reference and texture inputs.")
        box = [float(x) for x in args.box.split(",")]
        res = evaluate_texture_candidates(
            args.reference, box, args.candidates, target_contrast=args.target_contrast,
            expected_directional_pattern=args.expected_directional_pattern
        )

    text = json.dumps(res, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)
