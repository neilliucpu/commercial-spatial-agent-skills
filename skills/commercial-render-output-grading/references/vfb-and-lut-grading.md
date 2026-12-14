# VFB Highlight Lookdev & LUT Compatibility

## Auditing the Active Color Chain

Before tuning highlights or applying a LUT, trace the complete display pipeline from texture input through working space, VFB layers, and output encoding:

1. **Separate lighting/material from tone mapping and LUTs**: Tone operators (such as Hejl-Dawson filmic tonemapping) shape highlight roll-off, whereas `.cube` LUTs apply a 3D color transform. Linear EXR values above `1.0` do not mean detail is lost—check where clipping actually occurs in display output.
2. **Prevent double transforms**: Record the exact order of sRGB display correction, OCIO/ACEScg transforms, VFB Curves, and LUT layers. Never bake a view transform twice.
3. **Preserve ungraded masters**: Always retain a scene-linear multichannel EXR (no baked LUT) and an ungraded (0% LUT) display-referred PNG alongside the final graded image.

## Inspecting VFB Layer Trees (`inspect_vfb_curve.py`)

Given an exported VFB JSON layer tree, extract active tone operators, LUT layers, display corrections, and curve graphs read-only:

```powershell
python -B -X utf8 ./scripts/inspect_vfb_curve.py vfb_layers.json
```

- Computes deterministic SHA-256 `graph_sha256` across `curve_graph` control points and tangent handles, plus layer `enabled`, `opacity`, and `blend_mode`.
- Warns if multiple filmic tonemap operators are active or if an enabled LUT layer lacks a configured file.

## Auditing `.cube` LUTs (`lut_audit.py`)

Validate `.cube` LUT structure and compute SHA-256 fingerprints before loading them into VFB or OCIO:

```powershell
python -B -X utf8 ./scripts/lut_audit.py ./luts --out ./lut-index.json
```

- Verifies `LUT_3D_SIZE` / `LUT_1D_SIZE`, `DOMAIN_MIN` / `DOMAIN_MAX`, finite numeric rows, and exact row counts.
- Note that `.cube` files do not self-certify their intended input color space (`Linear`, `Log`, or `sRGB`); match the VFB Lookup Table layer's `lut_color_space` setting to the LUT's documented specification and verify via same-frame export comparisons.

## Cross-Host LUT & Grading Notes

| Host / Renderer | LUT Mechanism | Key Verification Checks |
| --- | --- | --- |
| **SketchUp + V-Ray** | VFB **Lookup Table** layer (`chaos.cc.lut`) | Match `lut_color_space` (Linear / Log / sRGB), `opacity`, and `save_in_file`; verify baking via same-frame PNG export with vs. without LUT. |
| **3ds Max + V-Ray** | VFB **Layers -> Lookup Table** | Capture full VFB layer stack and output color management; confirm whether grade is VFB-only or baked into saved PNG/JPG/EXR. |
| **Blender Cycles** | OCIO `FileTransform` or Compositor | Ensure Cycles renders scene-linear and OCIO view transform is not applied twice when grading `.cube` LUTs targeting sRGB/Rec.709. |
| **D5 Render** | Effect -> LUT -> Custom LUT | 3D `.cube` with Intensity slider; visual color effect only, not lighting. |

## Suite-Wide LUT Discipline

Keep a unified LUT and base curve across views within the same suite (`suite_color.py` verifies `curve`, `lut_sha256`, `mix`, and `graphs` across every view). Fix per-camera brightness or cast issues in lighting/exposure rather than swapping LUTs per shot.
