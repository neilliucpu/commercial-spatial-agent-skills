# Photographic HDRI Selection, Validation & Mounting

## Goal

Optimize photographic equirectangular HDRI lighting for commercial architectural interiors, prioritizing believable daylight direction, material readability, and repeatable results across camera suites.

## Invariants

- **Never fabricate HDRIs**: Never generate synthetic skies, gradients, procedural EXR/HDR maps, or repackaged 8-bit LDR images as HDRIs. If no suitable photographic HDRI is available, report the gap and request an authorized asset.
- **Preserve original assets**: Keep architectural geometry, cameras, materials, UVs, and source HDRI files untouched. Always record source path, checksum (SHA-256), resolution, and dynamic-range status.
- **Validate radiometric integrity**: Verify that candidate `.hdr` or `.exr` files are valid 2:1 equirectangular panoramas with usable dynamic range and load cleanly in the target renderer. Do not infer time of day or solar intensity solely from filenames.
- **Separate orientation from intensity**: Keep camera, exposure, white balance, and color management locked while sweeping HDRI azimuth angles.

## Selection & Rotation Workflow

1. **Define target lighting intent**: Identify renderer/version, camera views, and intended mood (clear daylight, overcast soft sky, warm late afternoon, dusk/evening).
2. **Index authorized library read-only**: Scan the project's authorized HDRI directory for valid `.hdr` / `.exr` files, rejecting corrupted or non-panoramic assets. Avoid format conversion unless required for host compatibility.
3. **Mount on Dome Light**:
   - In SketchUp + V-Ray, mount the HDRI in an Asset Editor **Dome Light** (`Bitmap` texture, spherical mapping) and enable **Adaptive Dome** when supported.
   - Verify how horizontal rotation interacts with the Dome icon orientation and `Use Transform` binding, and check whether background, GI, reflection, and refraction share the same map orientation.
   - Remove or disable redundant environment overrides or opaque exterior cards that block window portals.
4. **Sweep azimuth at fixed exposure**:
   - Start with neutral white/gray materials after shell and glazing are complete to judge pure light direction, window penetration, and shadow structure.
   - Test coarse azimuth candidates (e.g., 45-degree or 90-degree intervals) in a single controlled round, then refine promising angles (e.g., 10–15-degree steps) based on material relief, highlight placement, and interior depth. Never select an angle based on mean pixel brightness alone.
5. **Coordinate directional Sun (optional)**:
   - Check if the HDRI already contains a strong visible solar disc. If an added V-Ray Sun is needed for crisp interior floor pools, align its azimuth and elevation with the HDRI's dominant light direction.
   - Label deliberately offset sun angles as `artistic_deviation` and audit all views for conflicting double shadows or reflections.
6. **Tune intensity and practical balance**: Adjust Dome intensity first, then balance interior practical fixtures, `support_lights`, and camera EV. Re-verify wall/floor bounce and window-frame highlights once final PBR materials are active.
7. **Record reproducible preset**: Log HDRI file path, SHA-256, renderer build, azimuth angle, intensity multiplier, color space (`scene-linear`), sun alignment, test render paths, and review status.

## Cross-Backend Conceptual Mapping

While equirectangular HDR/EXR files are broadly portable, property names, rotation sign conventions, and intensity multipliers are **not** equivalent across engines:

| Role / Intent | SketchUp + V-Ray | 3ds Max + V-Ray | Blender Cycles |
| --- | --- | --- | --- |
| HDRI Base | Asset Editor `Dome Light` + `Bitmap` | `VRayLight` (Dome) + `VRayBitmap` | `World` + `Environment Texture` |
| Solar Accent | `SunLight` / Custom Orientation | `VRaySun` | `SUN` light |
| Practical Fixture | Rectangle / Spot / IES / Emissive | `VRayLight` / IES / Emissive | `LIGHT` / Emissive / IES Texture |
| Soft Local Fill | `Rectangle` (Invisible) | `VRayLight` Plane/Disc (Invisible) | `AREA` light |
| Light Grouping | `Light Select` / `LightMix` | `Light Select` / `LightMix` | `Light Groups` / Compositor passes |
| Color / LUT Chain | VFB Display + LUT Layer | VFB Display + LUT Layer | OCIO View Transform + Compositor |

*Note*: Always verify linear/raw color-space assignment on `.hdr`/`.exr` textures—never apply an sRGB gamma curve to scene-linear radiance maps.
