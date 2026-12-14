---
name: commercial-shot-and-reference
description: Determine camera framing, two-point perspective, focal lengths, aspect ratios, multi-view suite coverage, and reference-matching intent for commercial spaces (offices, dining, retail, showrooms, salons). Supports exact view replication, selective style borrowing, aesthetic-equivalent material screening, SketchUp Scene Page camera locking, and quantitative paired image sampling. Keeps geometry, furniture, lighting, and materials unchanged during camera-only tasks.
---

# Commercial Shot Framing & Reference Matching

## Determine Task & Reference Intent

- **Camera-only tasks**: Derive camera position and framing from room dimensions, circulation clearances, and sightline occlusions for the target sector and aspect ratio. Use lightweight native previews to lock framing while preserving all existing geometry, furniture, lighting, and materials.
- **Classify reference usage per image**: Distinguish `exact` (same-camera replication), `exact_or_equivalent` (replication with `aesthetic_equivalent` substitution where exact material assets are unavailable), `style` (borrowing mood/materials only), and `no_reference`. Number overview, transition, and close-up detail views independently.
- **Reconstruct or lock camera alignment**:
  - For frontal/axial elevation shots, verify camera direction against the actual wall normal, eye height relative to the composition datum, left/right margins, and foreground occlusions.
  - Reduce wide-angle edge distortion by moving camera position and refining composition with controlled vertical tilt/two-point perspective rather than mechanically widening FOV in place.
  - Always read back active camera position, target, projection, FOV axis (`hFov` vs. `vFov`), and output aspect ratio at the final render entry before locking.
- **Aesthetic-equivalent substitution (`match_mode: "aesthetic_equivalent"`)**: When a specific surface material (e.g., bespoke stone or parquet pattern) cannot be replicated 1:1 from available assets, never force crude 1D procedural stripes or stretched blotchy textures. Screen commercial library candidates with `scripts/aesthetic_evaluator.py` for tonal hierarchy, chromatic harmony, and surface refinement aligned with the full room.

## SketchUp Scene Pages & Engineering Camera Views

- **Safe single-Page camera update**: Before modifying a SketchUp Scene Page, verify the active model and read `page.use_camera?`. If `false`, pause camera writes and preserve existing flags. Activate the target Page, let the View settle, set the camera inside a model transaction, call `Page#update(PAGE_USE_CAMERA)` and check its return status. Record tags, active section planes (`Page#active_section_planes`), and Environment before/after, then save and cold-reopen to verify persistence.
- **Two-point perspective persistence**: Always read and verify `center_2d`, `scale_2d`, and the final exported projection alongside `perspective=true`—check two known vertical architectural lines in the rendered frame to confirm vertical convergence is truly corrected.
- **Named engineering views**: Save approved cameras as named Pages (e.g., `CAM_166`) and orthographic longitudinal/cross sections (e.g., `SEC_LONG_01`, `SEC_CROSS_01`) with section coordinates and measurement units documented.

## References & Scripts

- [Camera & Reference Matching Guide](references/camera-and-reference.md): Cross-backend camera parameter mapping, two-point perspective rules, paired sampling methodology, and suite coverage manifest schema.
- [scripts/aesthetic_evaluator.py](scripts/aesthetic_evaluator.py): Screen renders and texture candidates under `aesthetic_equivalent` rules and detect crude 1D stripe/blotch imitations.
- [scripts/measure_pair.py](scripts/measure_pair.py): Measure CIELAB L*a*b*, relative luminance Y, and contrast profiles across matched normalized boxes in display-referred sRGB pairs.
- [scripts/audit_suite.py](scripts/audit_suite.py): Audit multi-view reference-matching manifests, SHA-256 render receipts, and final delivery completeness.
- [scripts/summarize_camera_references.py](scripts/summarize_camera_references.py): Summarize aspect ratios, orientations, and view-angle distributions from indexed reference studies.
