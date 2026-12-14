# Multi-Camera Suite Color & Scene Coverage QA

## Diagnostic Scope

Use `look_check.py`, `scene_coverage.py`, and `suite_color.py` for read-only, deterministic verification of SketchUp + V-Ray flat `.vrscene` exports and 8-bit display-referred RGB renders. Automated checks produce `technical_pass`, `review`, or `blocked` statuses and **never** replace human visual sign-off.

## 1. Fast Triage & Haze Screening (`look_check.py`)

- **Route symptoms**: `python -B -X utf8 ./scripts/look_check.py route "haze and washed-out contrast, left door color mismatch"`
- **Single-image haze check**:
  ```powershell
  python -B -X utf8 ./scripts/look_check.py haze --image final.png --reference ref.jpg --native raw.png --scene view.vrscene --out haze.json
  ```
  Flags advisory display-RGB shifts against a comparable reference (`dark_lift >= 8`, `lost_range >= 12`, `lost_sat_pp >= 2`, `extra_clipped_pp >= 2`) and inspects `.vrscene` for active `EnvironmentFog`, `glare_on`, `use_dof`, or multiple active VFB LUTs.
- **Broken texture links & walkthrough preflight**:
  - `look_check.py links view.vrscene --out links.json`: Verifies all `TexBitmap` references (`RawBitmapBuffer` embedded pixels or external `BitmapBuffer` files).
  - `look_check.py walk plan.json --out walk.json`: Checks inch-exported `.vrscene` geometry bounds against `path_mm`, `interior_mm`, `clearance_mm`, `near_mm`, and optional circular aperture probes (`rings`).
- **Matching-component color drift (`pair`)**: Traces ray intersections through `RenderView` / `CameraPhysical` to verify each sampled ROI hits the expected `(node, slot)` and compares relative RGB and luminance residuals across paired instances.
- **Single-bay beam screening (`beam`)**: Compares shelf/cove light pool width (`width_top`, `width_mid`, `width_base`) and lower shoulder retention against a reference ROI.

## 2. Large-Scene Coverage (`scene_coverage.py`)

1. **Inventory unassigned slots**:
   ```powershell
   python -B -X utf8 ./scripts/scene_coverage.py view.vrscene --inventory --out inventory.json
   ```
   Lists all active `MtlSingleBRDF` material slots, `lights`, `GeomStaticMesh` health alerts (`flat`, `invalid_normals`, `opposed`), and unused materials (`inventory_only` is never a pass).
2. **Verify material roles, seam strips, and light profiles**:
   ```powershell
   python -B -X utf8 ./scripts/scene_coverage.py plan.json --out coverage.json
   ```
   - **Material roles (`roles`)**: Validates `conductor` (`min_metal`, `reflect_active`), `dielectric` (`max_metal`), `coated` (requires `basis`), roughness/glossiness range, mapped diffuse albedo, and normal/bump `detail` (`required`, `plain`, or `preview`).
   - **Seam strips (`probes`)**: Samples millimeter-scale grids across specified `axes`, `u`, `v`, `depth`, and `opaque` materials to detect geometric gaps or light-leak holes.
   - **Light profiles (`profiles`)**: Evaluates `fan` (wall-wash/shelf spread), `line` (continuous cove/strip ridge tracking), and `patch` (mean/median/p95/peak delta) against closed numeric limits.

## 3. Multi-Camera Suite Color Consistency (`suite_color.py`)

```powershell
python -B -X utf8 ./scripts/suite_color.py suite_plan.json --out suite_color.json
```

- **`scene` mode**: Requires >= 2 views; detects material slot drift (`same_material` fingerprints differing across views in the same suite).
- **`display` mode**: Enforces `display == "sRGB"`, `blend_space == "encoded_rgb"`, SHA-256 provenance across `render_receipt`, `request`, `log`, `rgb`, `plain`/`strong`/`final` grading receipts, pixel-level linear blend verification (`check_mix`, tolerance <= 1.021 8-bit steps), and per-region metric comparisons against `reference` and `old` renders.
