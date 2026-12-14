---
name: commercial-render-output-grading
description: Run test and production render preflight, read V-Ray Standalone progressive sampling logs, maintain step-receipt ledgers for crash recovery, inspect VFB highlight curves and .cube LUT compatibility, diagnose hazy/flat/washed-out renders, and audit multi-camera color consistency across SketchUp + V-Ray (and compatible DCC backends).
---

# Commercial Render Output & Grading

## Render Intent & Scope Selection

Before submitting a SketchUp + V-Ray render job or grading a rendered frame, confirm whether the task is:
1. **Local Diagnostic**: Isolate target objects, camera, and question (e.g., fixture light shape, seam leak, or single material slot). Reuse frozen scene exports where valid, preserve unaffected layers, and compare locked-camera before/after frames at 1:1 crop via `render-review-lightweight`.
2. **Production Render**: Validate representative camera framing, pixel density, active dependencies, and convergence first. Lock engine mode (`cpu`, `cuda-cpu`, `cuda-gpu`, `cuda-hybrid`, or `rtx`), sampling thresholds, output aspect ratio, and color-management chain before launching batch renders.
3. **Final Delivery & Grading**: Verify SHA-256 receipts for scene exports, raw Beauty/RGB renders, VFB/composited outputs, and final decoded PNG/EXR images across every required camera. Keep an ungraded (no-LUT) baseline alongside the graded output.

## Fast Triage (`look_check.py`)

When diagnosing visual defects or walkthrough/model-swap issues:
- **Mixed feedback routing**: `look_check.py route "<symptom description>"`
- **Hazy / washed-out / flat render**: `look_check.py haze --image final.png --reference ref.jpg --native raw.png --scene view.vrscene --out report.json`
- **Broken texture links after model swap**: `look_check.py links view.vrscene --out links.json`
- **Walkthrough path & clipping preflight**: `look_check.py walk plan.json --out walk.json`
- **Matching-component color drift**: `look_check.py pair plan.json --out pair.json`
- **Large-scene material/seam/light audit**: `scene_coverage.py scene.vrscene --inventory --out inventory.json` followed by `scene_coverage.py plan.json --out check.json`
- **Multi-camera suite color & LUT consistency**: `suite_color.py plan.json --out suite_check.json`

## VFB Curves, LUT Grading & Recovery

- **Separate lighting/material fixes from post**: Never use VFB curves or LUTs to mask missing illumination, broken textures, or geometric light leaks. If the raw linear Beauty pass lacks separation, return to lighting or surfacing first.
- **VFB highlight lookdev**: Inspect active VFB layer trees (`scripts/inspect_vfb_curve.py`), distinguish tone-mapping operators (e.g., Hejl-Dawson) from curves and LUTs, and avoid double-applying gamma or sRGB view transforms.
- **LUT compatibility**: Scan `.cube` files structurally (`scripts/lut_audit.py`), verify intended input space (Linear, Log, or sRGB), match the VFB Lookup Table color-space setting, and verify baking via same-frame export comparisons while preserving linear EXR masters.
- **Sampling & crash recovery**: Parse V-Ray Standalone logs (`scripts/read_vray_sampling.py`) for reached subdivisions, stop reasons, and error/warning counts; track long or multi-frame jobs in a local SQLite receipt ledger (`scripts/step_receipt.py`).

## References & Scripts

- [SketchUp + V-Ray Render Preflight](references/vray-sketchup-preflight.md): Standalone flags, engine locking, progressive noise targets, log reading, and step-receipt recovery.
- [VFB Highlight Lookdev & LUT Compatibility](references/vfb-and-lut-grading.md): VFB curve inspection, `.cube` LUT color-space matching across hosts, and same-frame bake verification.
- [Multi-Camera Suite Color & Scene Coverage QA](references/suite-color-qa.md): Using `look_check.py`, `scene_coverage.py`, and `suite_color.py` for haze triage, seam strips, light profiles, and suite color consistency.
