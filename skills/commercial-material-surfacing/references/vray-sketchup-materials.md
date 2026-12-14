# SketchUp + V-Ray Material Slots & Texture Binding

## Native Slot & Shader Auditing

V-Ray 7 (Update 5+) for SketchUp supports interactive rendering of native SketchUp PBR attributes (roughness, metallic, normal, AO) alongside Asset Editor shader overrides. Before trusting IPR previews for final delivery, verify active material bindings in **Production** mode, save, cold-reopen the `.skp`, and re-export `.vrscene`.

1. **Trace from visible face to active shader**:
   - From the locked camera and target region, trace visible faces through their full `InstancePath` to determine the effective material (face override vs. inherited group/component material vs. proxy sub-material).
   - Audit front vs. back faces on single-plane geometry and separate glazing slots (clear glass, low-iron glass, frosted/reeded glass) with explicit thickness, Fresnel IOR, and reflection/refraction visibility flags.
2. **Verify Roughness vs. Glossiness mode & scalar/color conversions**:
   - Inspect installed V-Ray shader properties to confirm whether the active BRDF uses Roughness or Glossiness.
   - When driving a `TextureFloat` slot from a color map where RGB luminance is needed, wire through an explicit `TexColorToFloat` (or `TexAColorChannel` when an explicit channel/alpha is required) rather than relying on implicit conversion.
   - Keep base color, normal, opacity, UV, and data-map color spaces consistent with their physical roles (`sRGB` for albedo/color maps; `Linear`/`Raw` for roughness, metallic, normal, and bump maps).
   - To isolate spatial roughness variation during lookdev, test a constant float value equal to the measured region mean before re-enabling noisy texture maps.
3. **Triage missing external texture links**:
   - Classify missing-asset warnings into three buckets: (a) **active shading path** (must fix immediately), (b) **disabled or legacy unused material** (purge or log), and (c) **pending verification**.
   - When relinking active maps, verify asset identity, input color space, and UV phase alignment; never rely on silent fallback colors on hero surfaces.
4. **Verify under locked lookdev conditions**:
   - Lock engine, camera, exposure, sampling, and display/LUT chain, then compare `Diffuse`, `Reflection`, and `Beauty` passes side by side.
   - Calibrate neutral dielectrics from physically plausible Fresnel and albedo baselines, separating matte fabrics, satin veneers, brushed metals, polished stone, and clear glass.
   - Align albedo, normal, roughness, and height maps generated from the same directional pattern to the exact same physical scale, axis orientation, and UV phase. Re-check near-field, grazing-angle, and post-denoiser texture retention at native render resolution.

## Asset Editor `BRDFVRayMtl` Diffuse Texture Binding Pattern

When updating a V-Ray `BRDFVRayMtl` diffuse input programmatically via verified Asset Editor APIs:

1. Inspect the target material (`get_asset`) to confirm `diffuse_color` (`scalar`) and `diffuse_tex` (`reference`), plus `owner`, `applicable`, and shared usage scope. Isolate shared materials before editing if only specific instances should change.
2. Check if a `TexBitmap` asset already exists; otherwise create one (`create_asset` with class `TexBitmap` and explicit `file` path) and read back `file` to confirm path binding.
3. Connect the bitmap via `reference_input` on `diffuse_tex` (`sourceAssetId = bitmap["id"]`) and independently read back `diffuse_tex.referenced.assetId` and `enabled == true`.
4. Export a temporary `.vrscene`, trace the target surface to `BRDFVRayMtl.diffuse` and its bitmap file, and render a locked-camera test frame. For editable `.skp` delivery, save, cold-reopen, re-export, and re-verify active asset IDs. Note that updating `diffuse_color` while `diffuse_tex` is enabled does not override the active texture map—explicitly unlink or disable `diffuse_tex` when switching to a flat color.
