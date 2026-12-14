---
name: render-review-lightweight
description: Generate lightweight JPEG previews, 1:1 inspection crops, and side-by-side A/B comparisons from full-resolution 3D renders on Windows for SketchUp, V-Ray, 3ds Max, Blender, and D5. Read full-resolution source files directly when measuring alpha, transparency, pixel values, channels, or noise.
---

# Lightweight Render Review

Review images are for visual navigation and localization only. When diagnosing haze, color casts, or luminaire profiles, measure the full-resolution source using [suite color screening](../commercial-render-output-grading/references/suite-color-qa.md) rather than estimating color from compressed thumbnails or collages.

Inspect only the views needed for the current step, keeping pixel dimensions and file counts bounded before compression. Use original source files for final delivery, archival, and exact pixel, noise, color, or AOV channel measurements.

Reuse an existing review image whenever the source image version, review mode, crop region, and display settings are unchanged and traceable. Re-generate when the source has been re-saved, settings change, or provenance cannot be verified.

- `preview`: Inspect composition, lighting contrast, and overall tone. Preserves aspect ratio with long edge <= 1280 px, stepping JPEG quality from Q84 down to Q70 (target <= 150 KB; falls back to 1024 px long edge if still over budget).
- `crop`: Inspect wood grain, fabric weave, seams, noise, and specular highlights at 1:1 native pixels. Origin is top-left after EXIF orientation correction. Specify bounds in pixels or normalized `[0, 1]` coordinates. Long edge <= 1024 px, starting at Q92 (target <= 250 KB; shrinks center-first to 768 px and steps down to Q85 if needed). Check `crop_rect` in the JSON output for exact bounds.
- `compare`: Side-by-side A/B comparison (or `-Layout vertical` for top/bottom) using matched framing and display chain, labeled `A` and `B` in the top-left corners. Combined long edge <= 1280 px using the preview size budget.
- Supported formats: PNG, JPEG, TIFF (first page for multi-page TIFF), BMP, and linear Rec.709 EXR (tone-mapped via local `ffmpeg` or `oiiotool` using per-channel Reinhard `x/(1+x)` to sRGB; saturated highlights may shift hue—use native display exports for exact color grading). Alpha channels are composited over neutral mid-gray (`RGB 128,128,128`).
- Transparency checks: Inspect the source file's pixel mode, bit depth, and Alpha channel or PNG `tRNS` directly rather than gray-composited JPEG previews.
- Output defaults to an `ai_review` folder next to input A (or specify `-OutputDirectory`). Existing filenames get incremented suffixes; source files are strictly read-only. Returns structured JSON (`ok`, dimensions, sizes, `quality_floor_hit`, `size_over_budget`, `crop_rect`) and exits non-zero on error.
- For multi-view suite reviews and independent visual sign-off, hand the clean reviewer context only the active review images and acceptance criteria, separating raw visual observations from root-cause hypotheses.
- Record scene, camera, lighting/color bindings, active material assignments, resolved/pending issues, and review paths in `render_journal.md` across multi-round handoffs.

## Usage

Resolve [make_review_image.ps1](./scripts/make_review_image.ps1) relative to the directory containing this `SKILL.md`, and pass your project input and output paths as parameters:

```powershell
$reviewSkillDir = '<path-to-render-review-lightweight>'
$review = Join-Path $reviewSkillDir 'scripts/make_review_image.ps1'

& $review -InputPath './renders/current.png' -OutputDirectory './renders/ai_review'
& $review -InputPath './renders/current.png' -Mode crop -X 560 -Y 290 -Width 520 -Height 420 -Label 'cabinet_wood_grain'
& $review -InputPath './renders/current.png' -Mode crop -Coordinates normalized -X 0.25 -Y 0.25 -Width 0.2 -Height 0.2 -Label 'fabric_weave'
& $review -Mode compare -InputPath './renders/previous.png' -ComparePath './renders/current.png'
```
