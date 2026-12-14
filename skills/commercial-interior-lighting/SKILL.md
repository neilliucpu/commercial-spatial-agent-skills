---
name: commercial-interior-lighting
description: Design and verify commercial interior lighting in SketchUp + V-Ray (and compatible DCC backends) for offices, showrooms, retail, dining, and hospitality. Select, validate, and rotate photographic HDRIs (Adaptive Dome), balance natural daylight with practical fixtures and accent lighting, enforce strict invisible fill-light policies (support_lights), diagnose hot spots, light leaks, flat GI, Tyndall/Environment Fog, and fixture light-pool behavior, and produce locked-camera readback and render evidence.
---

# Commercial Interior Lighting

## Purpose

Translate approved spatial uses, window daylight, physical luminaire layouts, and operating circuits into photographic commercial interior illumination. Distinguish early whether the task is exact view replication, selective feature borrowing, partial circuit verification, or full-scene lighting. Preserve already approved geometry, cameras, HDRIs, and materials unless explicitly in scope.

## Workflow

When a visual reference exists, start with low-cost single-frame or region checks to eliminate clearly mismatched light shapes before committing to full renders. Change only the mismatched variable per round and verify same-layer and cross-layer effects separately.

1. **Read back native state**: Capture the source scene, active camera, projection (two-point perspective / vertical shift), aspect ratio, exposure, white balance, display transform, target zones, and lighting circuits. Confirm reference intent and camera framing with `commercial-shot-and-reference` before locking lighting conditions.
2. **Trace light paths before tuning numbers**: Inspect light housings, window glazing, face normals, double-sided glass, daylight direction, material albedo/bounce, and which emitters actually reach each target surface. Establish a clean, reproducible baseline before adding layers.
3. **Establish natural daylight base (HDRI + Sun)**:
   - For daytime scenes or rooms with effective daylight openings, use an authorized photographic equirectangular HDRI on a V-Ray Dome Light (enable **Adaptive Dome** where supported).
   - Verify HDRI orientation, highlight contrast, and deep-room bounce at fixed exposure. Never fabricate synthetic HDRIs or modify/overwrite original source HDRIs.
   - When directional sunlight is needed, align the Sun orientation with the dominant light source in the HDRI (or explicitly tag intentional artistic deviations).
   - For windowless, deep-enclosed, or night scenes, drive illumination primarily from practical fixtures.
4. **Place and account for practical fixtures and accent lights**:
   - Preserve luminaire housings, mounting coordinates, and counts per the approved layout. Register which light or light group serves each target surface.
   - Decorative shells may use separate accent/display lights (e.g., off-axis grazing or product spots) tracked by target zone; physical-spec verification passes must use manufacturer photometry (IES) with accent fill disabled.
   - Isolate target circuits when verifying fixture emission vs. diffuser glow vs. bounce. For designated target surfaces, log light axis direction, first-hit geometry, glazing transmission, and resulting light-pool spread, falloff, and edge softness.
5. **Control volumetric/Tyndall beams carefully**:
   - Verify opening geometry, occluders, and directional source first. Lock camera, exposure, and grading, then compare: (a) base scene, (b) directional sun/spot only, and (c) added volumetric medium (e.g., V-Ray Environment Fog).
   - Scope Environment Fog to participating lights and bounded regions; inspect exterior backgrounds, black levels, reflections, beam angle, and frame-to-frame noise. If black levels wash out gray without clear benefit, revert to the fog-free baseline.
6. **Verify via native readback and controlled renders**:
   - Separate file readability, API writability, native render output, and visual acceptance.
   - For VFB curves, highlight roll-off, and LUT application, hand off after lighting stabilizes to `commercial-render-output-grading` while keeping an ungraded (no-LUT) baseline render.
   - Use `render-review-lightweight` for lightweight full-frame previews and 1:1 inspection crops of dark corners, fabrics, and glass edges.

## Invisible Fill Light Policy (`support_lights`)

Record the active `support_lights` policy at project start:

- **Default values**: `allowed` for commercial visualization; `forbidden` for pure physical daylight/photometric verification; explicit project-specified settings override defaults.
- If set to `ask`, confirm once with the user before introducing the first invisible fill light.
- Use only the minimum necessary soft fill lights. Every round manifest must log each active invisible fill light: `id`, `position`, `direction`, `intensity` and `unit`, and `role` (`FILL_LOCAL` or `FILL_AMBIENT`), along with an off/on comparison render.

## Scope Protection & Asset Isolation

- Protect approved zones, cameras, original HDRIs, shared materials, default exposure, and unrelated circuits within their defined scope.
- Before editing shared emissive materials or luminaire definitions, audit all component instances referencing that definition and isolate only the target instances (`Make Unique` / isolated material copy).
- When modifying external links (HDRI, IES, `.vrmat`), rebind on an isolated working copy, save, cold-reopen the scene, and verify the active persisted paths.
- Consult [vray-sketchup-lighting.md](references/vray-sketchup-lighting.md) for SketchUp + V-Ray Ruby API, Asset Editor, and component-embedded fixture workflows; [hdri-workflow.md](references/hdri-workflow.md) for photographic HDRI selection and validation; and [diagnostics-and-qa.md](references/diagnostics-and-qa.md) for symptom troubleshooting and LT-lite / `render_qa.py` checks.

## Acceptance & Handoff

For every camera view, record:
- Camera parameters, resolution, and output color space
- Active light definitions, circuits, HDRI/IES paths, and `support_lights` log
- Before/after comparison renders (including no-LUT baseline) and render logs or blockers
- Independent verification status for file readability, API/host readback, native export/render, and visual review logged in `render_journal.md`
