#!/usr/bin/env python3
"""Report explainable code-value signals in an 8-bit PNG/JPEG render.

This is not an aesthetic, exposure, photometric, noise, or halo validator.
No source is resized, edited, color-transformed, or overwritten.

Examples:
  python -B -X utf8 ./render_qa.py view.png --json
  python -B -X utf8 ./render_qa.py view.png --input-space display-referred-srgb --roi 100 100 900 700 --mask review-mask.png --output report.json

ROI coordinates use the EXIF-oriented raster and an exclusive right/bottom
edge. Masks must match that raster, be 1-bit/8-bit grayscale PNGs, and select
nonzero pixels. ROI, mask, and fully opaque source pixels are intersected.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
import warnings

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError


SCHEMA_VERSION = "1.0"
INPUT_SPACES = ("unknown", "display-referred-srgb", "scene-linear")
LIMITATIONS = [
    "Decoded RGB code values are image samples, not luminance, lux, or scene-linear radiance.",
    "A channel at 255 is an upper encoding endpoint; this alone does not prove scene highlight loss or overexposure.",
    "Near-high and dark-code candidates can be intentional emitters, backgrounds, dark materials, shadows, or tone-mapped values.",
    "Image-space statistics cannot establish halos, bloom/glare, light-source contribution, missing illumination, or aesthetic acceptance.",
    "No ICC, gamma, LUT, view transform, or exposure is applied or inferred; the declared input space is not independently verified.",
    "Partially transparent and fully transparent pixels are excluded; compositing against a chosen background requires a separate display-referred export.",
    "Grid cells describe image regions, not equal-reflectance surfaces or architectural lighting zones.",
]


class QAError(ValueError):
    """An unsupported input or unsafe/ambiguous report request."""


def _png_bit_depth(path: Path) -> int:
    with path.open("rb") as stream:
        header = stream.read(29)
    if len(header) < 29 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise QAError(f"Invalid PNG header: {path}")
    if struct.unpack(">I", header[8:12])[0] != 13:
        raise QAError(f"Invalid PNG IHDR length: {path}")
    return header[24]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _open_image(path: Path, *, mask: bool = False):
    if path.suffix.lower() in {".exr", ".hdr", ".pic"}:
        raise QAError("EXR/HDR radiance inputs are unsupported; export a documented 8-bit display-referred PNG/JPEG first.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as source:
                file_format = source.format
                if file_format not in ({"PNG"} if mask else {"PNG", "JPEG"}):
                    raise QAError(f"Unsupported {'mask' if mask else 'image'} format {file_format!r}; expected {'grayscale PNG' if mask else '8-bit PNG/JPEG'}.")
                bit_depth = _png_bit_depth(path) if file_format == "PNG" else getattr(source, "bits", 8)
                if bit_depth != 8 and not (mask and bit_depth == 1):
                    raise QAError(f"Unsupported bit depth {bit_depth}; refusing implicit conversion to 8-bit.")
                if getattr(source, "n_frames", 1) != 1:
                    raise QAError("Animated/multiframe images are unsupported; provide a single frame.")
                permitted = {"1", "L"} if mask else {"RGB", "RGBA", "L", "LA", "P"}
                if source.mode not in permitted:
                    raise QAError(f"Unsupported mode {source.mode!r}; export {'grayscale mask' if mask else '8-bit RGB/RGBA display image'} explicitly.")
                if mask and "transparency" in source.info:
                    raise QAError("Masks with transparency are ambiguous; use an opaque grayscale PNG.")
                metadata = {
                    "format": file_format,
                    "stored_mode": source.mode,
                    "bit_depth": bit_depth,
                    "stored_size": list(source.size),
                    "exif_orientation": int(source.getexif().get(274, 1)),
                    "icc_profile_present": bool(source.info.get("icc_profile")),
                    "png_gamma_metadata": source.info.get("gamma"),
                    "png_srgb_metadata_present": "srgb" in source.info,
                }
                source.load()
                oriented = ImageOps.exif_transpose(source)
                decoded = oriented.copy() if mask else oriented.convert("RGBA")
                return decoded, metadata
    except QAError:
        raise
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning, ValueError, TypeError, SyntaxError) as exc:
        raise QAError(f"Cannot read {'mask' if mask else 'image'} {path}: {exc}") from exc


def hdri_yaw(before, after, expected_delta):
    """Measure the signed change about project world +Z at fixed elevation."""
    if any(not isinstance(vector, list) or len(vector) != 3
           or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)
           or not math.isclose(math.hypot(*vector), 1, abs_tol=1e-6, rel_tol=0)
           or math.hypot(*vector[:2]) < 1e-6 for vector in (before, after)):
        raise QAError("HDRI native orientation requires unit world vectors with a defined horizontal azimuth.")
    if not math.isclose(before[2], after[2], abs_tol=1e-6, rel_tol=0):
        raise QAError("HDRI comparison altered the elevation angle.")
    x, y = before[:2]
    u, v = after[:2]
    delta = math.degrees(math.atan2(x * v - y * u, x * u + y * v))
    if not math.isclose(delta, expected_delta, abs_tol=0.01, rel_tol=0):
        raise QAError(f"HDRI world orientation delta does not match approved angle: {delta:.6f} deg / {expected_delta:.6f} deg")
    return delta


def _cube_lut(path: Path):
    size, rows = None, []
    seen = set()
    with path.open(encoding="utf-8-sig") as source:
        for number, line in enumerate(source, 1):
            parts = line.partition("#")[0].split()
            if not parts:
                continue
            name, values = parts[0].upper(), parts[1:]
            if name in {"TITLE", "LUT_3D_SIZE", "DOMAIN_MIN", "DOMAIN_MAX"}:
                if name in seen or rows:
                    raise QAError(f"Duplicate or misplaced LUT header field at line {number}")
                seen.add(name)
                if name == "TITLE":
                    continue
                if name == "LUT_3D_SIZE" and len(values) == 1 and values[0].isdigit():
                    size = int(values[0])
                    continue
                if name in {"DOMAIN_MIN", "DOMAIN_MAX"} and len(values) == 3:
                    bound = 0 if name == "DOMAIN_MIN" else 1
                    if all(float(value) == bound for value in values):
                        continue
                raise QAError(f"Only standard [0, 1] unit-domain 3D .cube LUTs are supported (line {number})")
            if size is None or size < 2 or len(parts) != 3 or len(rows) >= size ** 3:
                raise QAError(f"Invalid or overflowing 3D LUT data row at line {number}")
            sample = tuple(float(value) for value in parts)
            if not all(math.isfinite(value) for value in sample):
                raise QAError(f"LUT data contains non-finite values at line {number}")
            rows.append(sample)
    if size is None or size < 2 or size ** 3 != len(rows):
        raise QAError("Incomplete 3D LUT table")
    return np.asarray(rows, dtype=np.float64).reshape((size, size, size, 3))


def _display_tags(path: Path):
    with Image.open(path) as image:
        return tuple(image.info.get(field) for field in ("icc_profile", "srgb", "gamma", "chromaticity"))


def _comparison_frames(first_path, second_path):
    first_path, second_path = Path(first_path), Path(second_path)
    first, first_meta = _open_image(first_path)
    second, second_meta = _open_image(second_path)
    for meta in (first_meta, second_meta):
        if meta["format"] != "PNG" or meta["stored_mode"] not in {"RGB", "RGBA"} or meta["exif_orientation"] != 1:
            raise QAError("Per-camera comparison only accepts single-frame 8-bit RGB/RGBA PNGs without orientation tags.")
    if first.size != second.size or first_meta["stored_mode"] != second_meta["stored_mode"]:
        raise QAError("Comparison frames differ in dimensions or RGB/alpha mode.")
    if _display_tags(first_path) != _display_tags(second_path):
        raise QAError("Comparison altered PNG color-management metadata.")
    return np.asarray(first), np.asarray(second), list(first.size)


def verify_hdri_frames(before_path, after_path):
    before, after, _ = _comparison_frames(before_path, after_path)
    if not np.array_equal(before[:, :, 3], after[:, :, 3]):
        raise QAError("HDRI orientation comparison altered alpha transparency.")
    changed = int(np.count_nonzero(np.any(before[:, :, :3] != after[:, :, :3], axis=2)))
    if changed == 0:
        raise QAError("HDRI orientation change produced no measurable pixel difference between renders.")
    return changed


def verify_same_frame_lut(base_path, graded_path, lut_path):
    """Independently replay one fully applied display-RGB 3D CUBE on immutable base pixels."""
    lut_path = Path(lut_path)
    src, dst, size = _comparison_frames(base_path, graded_path)
    if not np.array_equal(src[:, :, 3], dst[:, :, 3]):
        raise QAError("Same-frame LUT comparison altered alpha transparency.")
    if lut_path.suffix.lower() != ".cube":
        raise QAError("Same-frame LUT verification only accepts an approved .cube file.")
    table = _cube_lut(lut_path)
    upper = len(table) - 1
    max_error, changed = 0, 0
    for first in range(0, src.shape[0], 128):
        pixels = src[first:first + 128, :, :3]
        result = dst[first:first + 128, :, :3]
        index = pixels.astype(np.float64) * (upper / 255)
        low = np.floor(index).astype(np.intp)
        high = np.minimum(low + 1, upper)
        fraction = index - low
        values = np.zeros_like(index)
        for r in (0, 1):
            for g in (0, 1):
                for b in (0, 1):
                    chosen = [high[:, :, axis] if step else low[:, :, axis] for axis, step in enumerate((r, g, b))]
                    weight = [fraction[:, :, axis] if step else 1 - fraction[:, :, axis]
                              for axis, step in enumerate((r, g, b))]
                    values += table[chosen[2], chosen[1], chosen[0]] * (weight[0] * weight[1] * weight[2])[:, :, None]
        expected = np.rint(np.clip(values, 0, 1) * 255).astype(np.int16)
        max_error = max(max_error, int(np.abs(expected - result.astype(np.int16)).max()))
        changed += int(np.count_nonzero(np.any(pixels != result, axis=2)))
    if max_error > 1:
        raise QAError(f"Delivered image does not match single-pass LUT replay on the base image; max diff {max_error} 8-bit code values.")
    return {"size": size, "changed_pixels": changed, "max_code_error": max_error}


def _count(mask: np.ndarray) -> dict:
    count = int(np.count_nonzero(mask))
    return {"count": count, "percent_of_selected": 100.0 * count / mask.size if mask.size else None}


def _signals(pixels: np.ndarray, near_high: int, dark: int) -> dict | None:
    if pixels.shape[0] == 0:
        return None
    return {
        "mean_rgb_code_values": [float(x) for x in pixels.mean(axis=0)],
        "rgb_code_percentiles": {
            str(p): [float(x) for x in np.percentile(pixels, p, axis=0)]
            for p in (0, 1, 50, 99, 100)
        },
        "upper_bound_per_channel": {
            channel: _count(pixels[:, index] == 255)
            for index, channel in enumerate(("r", "g", "b"))
        },
        "any_channel_at_upper_bound": _count(np.any(pixels == 255, axis=1)),
        "all_channels_at_upper_bound": _count(np.all(pixels == 255, axis=1)),
        "all_channels_at_lower_bound": _count(np.all(pixels == 0, axis=1)),
        "near_high_any_channel": _count(np.any(pixels >= near_high, axis=1)),
        "near_high_all_channels": _count(np.all(pixels >= near_high, axis=1)),
        "dark_all_channels": _count(np.all(pixels <= dark, axis=1)),
    }


def analyze(
    path: str | Path,
    *,
    input_space: str = "unknown",
    roi: tuple[int, int, int, int] | None = None,
    mask_path: str | Path | None = None,
    near_high: int = 250,
    dark: int = 12,
    grid: int = 3,
) -> dict:
    """Read only; count original-resolution code values, never return pass/fail.

    `unknown` permits raw code statistics without a display/scene-brightness
    interpretation. A declared scene-linear input is refused even if saved as
    PNG/JPEG. Thresholds select review candidates, not acceptance percentages.
    """
    if input_space not in INPUT_SPACES:
        raise QAError(f"input_space must be one of {INPUT_SPACES}.")
    if input_space == "scene-linear":
        raise QAError("Scene-linear input is unsupported; export a documented display-referred review image first.")
    if not (isinstance(near_high, int) and isinstance(dark, int) and 0 <= dark < near_high <= 255):
        raise QAError("Thresholds must be integers satisfying 0 <= dark < near_high <= 255.")
    if not isinstance(grid, int) or not 0 <= grid <= 16:
        raise QAError("grid must be an integer from 0 (disabled) to 16.")
    source_path = Path(path).resolve()
    image, metadata = _open_image(source_path)
    rgba = np.asarray(image, dtype=np.uint8)
    height, width = rgba.shape[:2]
    if roi is None:
        box = (0, 0, width, height)
    else:
        if len(roi) != 4 or any(not isinstance(x, int) for x in roi):
            raise QAError("ROI must contain four integer pixel coordinates.")
        box = tuple(roi)
        if not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height):
            raise QAError(f"ROI must be a nonempty rectangle within the oriented {width}x{height} raster.")
    selected = np.zeros((height, width), dtype=bool)
    x0, y0, x1, y1 = box
    selected[y0:y1, x0:x1] = True
    resolved_mask = None
    if mask_path is not None:
        resolved_mask = Path(mask_path).resolve()
        mask_image, _ = _open_image(resolved_mask, mask=True)
        if mask_image.size != (width, height):
            raise QAError(f"Mask size {mask_image.size} does not match the oriented image size {(width, height)}.")
        selected &= np.asarray(mask_image) != 0
    before_alpha_count = int(selected.sum())
    opaque = rgba[:, :, 3] == 255
    selected &= opaque
    count = int(selected.sum())
    pixels = rgba[:, :, :3][selected]
    report = {
        "schema_version": SCHEMA_VERSION,
        "status": "analyzed" if count else "no_selected_pixels",
        "acceptance": "not_assessed",
        "source": {
            "path": str(source_path),
            "sha256": _sha256(source_path),
            **metadata,
            "oriented_size": [width, height],
            "analysis_resolution": [width, height],
            "input_space_declared": input_space,
            "input_space_verified": False,
            "color_transform_applied": False,
            "resized": False,
        },
        "selection": {
            "coordinate_system": "EXIF-oriented raster; xyxy pixels; right/bottom exclusive",
            "roi_xyxy": list(box),
            "mask_path": str(resolved_mask) if resolved_mask else None,
            "mask_rule": "nonzero grayscale pixels selected; intersected with ROI",
            "alpha_policy": "fully_opaque_only",
            "total_raster_pixels": width * height,
            "roi_and_mask_pixels": before_alpha_count,
            "excluded_nonopaque_pixels_in_roi_and_mask": before_alpha_count - count,
            "selected_pixels": count,
        },
        "thresholds": {
            "upper_encoding_bound": 255,
            "lower_encoding_bound": 0,
            "near_high_inclusive": near_high,
            "dark_inclusive": dark,
            "automatic_acceptance_percentage": None,
        },
        "definitions": {
            "upper_bound_per_channel": "Selected channel code == 255; encoding-endpoint candidate, not proven overexposure.",
            "any_channel_at_upper_bound": "At least one selected RGB channel equals 255.",
            "all_channels_at_upper_bound": "All three selected RGB channels equal 255.",
            "all_channels_at_lower_bound": "All three selected RGB channels equal 0.",
            "near_high_any_channel": "At least one selected RGB channel >= near_high_inclusive.",
            "near_high_all_channels": "All three selected RGB channels >= near_high_inclusive.",
            "dark_all_channels": "All three selected RGB channels <= dark_inclusive; dark-code candidate, not proven missing illumination.",
            "percent_of_selected": "100 * matching pixel count / selected opaque pixels in this report or grid cell.",
        },
        "signals": _signals(pixels, near_high, dark),
        "spatial_grid": [],
        "limitations": LIMITATIONS.copy(),
    }
    if input_space == "unknown":
        report["limitations"].append("Input encoding is unknown; do not interpret these code values as calibrated sRGB brightness.")
    if grid:
        for row in range(grid):
            for col in range(grid):
                gx0, gx1 = col * width // grid, (col + 1) * width // grid
                gy0, gy1 = row * height // grid, (row + 1) * height // grid
                cell_selected = selected[gy0:gy1, gx0:gx1]
                cell_pixels = rgba[gy0:gy1, gx0:gx1, :3][cell_selected]
                report["spatial_grid"].append({
                    "row": row,
                    "column": col,
                    "bbox_xyxy": [gx0, gy0, gx1, gy1],
                    "selected_pixels": int(cell_selected.sum()),
                    "signals": _signals(cell_pixels, near_high, dark),
                })
    return report


def write_json_report(report: dict, path: str | Path) -> Path:
    """Create a new JSON file; never replace a source, mask, or existing file."""
    output = Path(path).resolve()
    protected = [Path(report["source"]["path"]).resolve()]
    if report["selection"]["mask_path"]:
        protected.append(Path(report["selection"]["mask_path"]).resolve())
    if output in protected:
        raise QAError("Report output must differ from the source image and ROI mask.")
    serialized = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    try:
        with output.open("x", encoding="utf-8") as stream:
            stream.write(serialized)
    except FileExistsError as exc:
        raise QAError(f"Report output already exists; choose a new path: {output}") from exc
    except OSError as exc:
        raise QAError(f"Cannot create report {output}: {exc}") from exc
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", type=Path)
    parser.add_argument("--input-space", choices=INPUT_SPACES, default="unknown")
    parser.add_argument("--roi", type=int, nargs=4, metavar=("X0", "Y0", "X1", "Y1"))
    parser.add_argument("--mask", type=Path, help="1-bit/8-bit grayscale PNG; nonzero selects pixels")
    parser.add_argument("--near-high", type=int, default=250, help="inclusive code-value candidate threshold, not clipping")
    parser.add_argument("--dark", type=int, default=12, help="inclusive per-channel dark-code candidate threshold")
    parser.add_argument("--grid", type=int, default=3, help="spatial grid dimension; 0 disables it")
    parser.add_argument("--json", action="store_true", help="print JSON to stdout")
    parser.add_argument("--output", type=Path, help="create a new JSON report; refuses existing paths")
    args = parser.parse_args(argv)
    try:
        report = analyze(args.image, input_space=args.input_space, roi=tuple(args.roi) if args.roi else None,
                         mask_path=args.mask, near_high=args.near_high, dark=args.dark, grid=args.grid)
        output = write_json_report(report, args.output) if args.output else None
    except QAError as exc:
        print(f"render_qa: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(f"Status: {report['status']}; acceptance: not assessed")
        print(f"Selected opaque pixels: {report['selection']['selected_pixels']}")
        if report["signals"] is not None:
            for key in ("any_channel_at_upper_bound", "all_channels_at_upper_bound", "near_high_any_channel", "dark_all_channels"):
                signal = report["signals"][key]
                print(f"{key}: {signal['count']} ({signal['percent_of_selected']:.4f}% of selected)")
        print("Code-value candidates only; inspect the image and renderer passes. No halo, exposure, lighting, or aesthetic verdict.")
        if output:
            print(f"Created report: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
