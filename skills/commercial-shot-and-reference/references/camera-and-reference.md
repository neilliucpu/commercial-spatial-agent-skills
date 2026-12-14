# Camera Framing & Reference Matching Reference

## Photographic Framing Principles

1. **Standpoint before FOV**: Select subject, physically valid standpoint, and sightline before adjusting focal length or aspect ratio. Never delete walls, clip through partitions, or distort room dimensions just to fit furniture into frame.
2. **Foreground & edge discipline**: Avoid pressing wide-angle lenses against table corners, chair backs, or upper cabinet edges. Prefer stepping back or adjusting camera target/height before widening FOV.
3. **Verticals & two-point perspective**: Keep vertical architectural lines straight in primary interior views using horizontal camera leveling and restrained vertical lens shift/two-point tilt. Detail close-ups may use deliberate pitch without mechanical vertical straightening.
4. **Aspect ratio & resolution scaling**: Do not assume a single aspect ratio (e.g., 9:16 or 0.5x ultra-wide) fits every commercial sector. Once a framing is approved, upscale pixel dimensions strictly at the locked aspect ratio (e.g., 1080x1920 for 9:16) without shifting the camera.
5. **Distinguish horizontal vs. vertical FOV**: Never assume the same numeric FOV means the same framing across aspect ratios or engines (`hFov = 2 * atan(tan(vFov / 2) * aspect)`).

## Cross-Backend Camera Parameter Mapping

Share shot role, target IDs, standpoint constraints, aspect ratio, and visual acceptance across backends; never assume identical FOV axis definitions, shift units, or class names without native readback.

| Backend | Native Camera & Key Readback Fields |
| --- | --- |
| **SketchUp + V-Ray** | SketchUp `Camera` (`eye`, `target`, `up`, `fov`, `fov_is_height?`, `aspect_ratio`, `perspective?`) plus `center_2d` / `scale_2d` for Two-Point Perspective (`PAGE_USE_CAMERA` on Scene Pages). Verify V-Ray Vertical Lens Tilt, DOF, and exposure in final export/Production. |
| **3ds Max + V-Ray** | `VRayPhysicalCamera` or Max Physical Camera: exposure mode, film gate / sensor width, render aspect / pixel aspect, FOV axis, vertical/horizontal shift, and near/far clipping planes. |
| **Blender Cycles** | Camera object transform, `lens`, `sensor_width`, `sensor_height`, `sensor_fit`, `shift_x`, `shift_y`, render resolution, pixel aspect, and verified `view_frame` / test render under locked OCIO settings. |

## Reference-Matching Diagnostic Workflow

1. **Inventory all inputs**: Count unique files (via SHA-256), views, aspect ratios, and reference roles (`target`, `revision`, `duplicate`, `material_source`).
2. **Lock a clean baseline render**: Verify scene/export parity, active lights/materials, camera projection, and color/display transform. Inspect lightweight full-frame previews first to confirm silhouette and perspective alignment without stretching images.
3. **Log visual first-impression differences before numbers**: Note focal anchor, primary bright regions, deepest shadows, and 1:1 crop details (cast-shadow edges, panel joints, reflections, wood/fabric scale). For each discrepancy, record observation, plausible cause, alternative hypothesis, low-cost discriminating test, and protected regions.
4. **Paired quantitative sampling (`measure_pair.py`)**:
   - Define corresponding normalized `[x0, y0, x1, y1]` rectangles on matching surfaces in both the 8-bit sRGB reference and the locked-camera render (avoiding narrow edges, clipped specular bulbs, or mixed shadow boundaries).
   - Compare median CIE L*a*b* and relative luminance Y (`Y10`, `Y50`, `Y90`), luminance ratios (`ratios`), and directional lightness gradients (`profiles` with `tolerance_L`).
   - Treat single-point coordinates as diagnostic evidence, never as an automatic whole-frame pass.

```json
{
  "regions": {
    "wood_lit": {"reference": [0.44, 0.61, 0.49, 0.65], "render": [0.45, 0.62, 0.50, 0.66]},
    "wood_shade": {"reference": [0.43, 0.75, 0.47, 0.80], "render": [0.42, 0.76, 0.46, 0.81]}
  },
  "ratios": {"wood_lit_over_shade": ["wood_lit", "wood_shade"]}
}
```

## Aesthetic Equivalence & Suite Audit

- **Screening with `aesthetic_evaluator.py`**:
  - `rank-textures`: Ranks candidate base-color textures against a reference patch for natural contrast (`P90/P10`) while vetoing crude 1D stripe/band artifacts.
  - `evaluate`: Computes tonal hierarchy (35%), chromatic harmony (30%), surface refinement (20%), and whole-frame curve parity (15%), outputting `passed` (`holistic_score >= 78.0` and zero crude-imitation/appearance findings).
- **Suite manifest audit (`audit_suite.py`)**:
  - Tracks `intent` (`exact`, `exact_or_equivalent`, `style`, `no_reference`), `input_files`, `references` (`file`, `view`, `role`), and per-view `native_render`, `render_receipt` (matching `output_sha256`, `camera`, and `size` against `final_min_long_edge`), `material_evidence`, `aesthetic_report`, `quality` (`preview`/`final`), and `visual_review` (`pass`/`fail`/`pending`).
  - Run with `--final` prior to final delivery to confirm zero missing views, zero duplicate render files across views, and verified SHA-256 chains.
