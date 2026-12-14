---
name: commercial-material-surfacing
description: Audit and configure physical PBR material slots, texture maps, UV seam alignment, wood-grain direction and scale, roughness/glossiness modes, glass slot separation, missing texture links, and input color spaces in SketchUp + V-Ray (and compatible DCC backends). Diagnose inconsistent finishes across matching components, plastic-looking fabrics/velvet, or washed-out wood tones under locked lighting.
---

# Commercial Material Surfacing

## Diagnostic-First Workflow

Before tweaking shader sliders, isolate whether an observed color shift, wrong reflection, or texture tiling issue stems from the **source texture**, **geometry/UV mapping**, **active slot binding**, **lighting**, or **display/LUT transform**.

1. **Trace active bindings from visible faces**:
   - Identify the material ID, target component, and exact face/slot/instance path producing the rendered pixels.
   - Check front/back face assignments, group/component inheritance, proxy sub-materials, and shared material definitions before editing.
2. **Define aesthetic equivalence from traceable evidence**:
   - Use real sample boards, reference photography, or verified PBR libraries to specify target hue family, relative value, grain direction, physical scale, micro-surface relief, and specular response.
   - When source images cannot prove substrate thickness or manufacturer SKU, record those attributes as pending verification.
3. **Align UVs, scale, and grain direction**:
   - Verify texture scale in real-world meters/millimeters, phase alignment across adjacent panels, and wood-grain orientation (vertical stiles vs. horizontal rails/shelves) against approved physical seams.
   - Hand off physical panel seam geometry or modeling offsets to `dcc-modeling-control`.
4. **Verify PBR maps, glossiness/roughness, and color spaces**:
   - Confirm whether the host shader expects **Roughness** or **Glossiness** before attaching grayscale data maps.
   - Ensure data maps (roughness, glossiness, metallic, normal, bump, height, AO) are assigned linear/`Non-Color`/`Raw` color spaces—never sRGB.
   - Separate clear architectural glass slots from tinted, frosted, or reflective mirror slots; verify thickness, Fresnel IOR, and absence of coplanar double faces.
5. **Inspect fabrics, finishes, and matching components under locked lighting**:
   - For fabrics and velvet that look plasticky, audit base albedo, weave scale, grazing/sheen falloff, micro-bump scale, and specular roughness at 1:1 close-up crops.
   - For matching components (e.g., left/right doors or paired cabinets) showing color or sheen differences, check instance orientation, flipped normals, per-instance material overrides, and asymmetric illumination before altering the shader.
   - Lock camera, lighting, and display transforms, and capture full-frame + 1:1 crops via `render-review-lightweight` for before/after verification.

## References & Scripts

- [SketchUp + V-Ray Material Slots & Texture Binding](references/vray-sketchup-materials.md): Native SketchUp PBR inspection, V-Ray `BRDFVRayMtl` texture binding, `TexColorToFloat`, missing-link triage, and UV/scale verification.
- [scripts/audit_materials.py](scripts/audit_materials.py): Read-only Blender shader/material audit script checking surface outputs, Principled BSDF parameters, `Non-Color` texture color-space compliance, UV layers, and material-class rules (metal, wood, liquid).
