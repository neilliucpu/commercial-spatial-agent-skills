# Lighting Diagnostics, LT-Lite & Quantitative QA

## Symptom-Driven Troubleshooting

Keep camera, exposure, and display transforms locked; change only one explanatory variable group per round and save isolated pass comparisons before tuning global intensities.

| Symptom | Primary Checks | Avoid |
| --- | --- | --- |
| **Bulbs look bright, room stays dark** | Verify an actual physical emitter exists inside the housing and is enabled; check if opaque shade geometry or duplicate meshes block output; inspect wattage units, single/double-sidedness, GI bounce, and surface albedo. | Raising emissive multiplier alone (creates white speckles) or boosting global camera EV prematurely. |
| **Ceiling is black, lower room is lit** | Check upward light component, shade top openings, soffit/beam clearance, and ceiling albedo. Add physically plausible uplighting or cove strips where geometry permits. | Placing unshielded floating area lights across beams or turning off shadow casting. |
| **Localized blowouts while other zones are dark** | Audit key-to-fill ratio, overly narrow beam angles, fixture distance to surface, and power-unit/area scaling. Establish broad ambient readability before adding tight accents. | Compressing highlights in post to hide broken energy balance. |
| **Scene looks flat, gray, or yellow** | Check for excessive unmotivated fill lights, wrong white balance, double gamma/LUT application, yellowish base albedos, heavy fog, or over-desaturation. Temporarily disable fill/fog/LUT to inspect raw lighting. | Switching off client-required practical fixtures to mask flat daylight. |
| **Blown-out windows or dusk looks pitch black** | Separate sky illumination, visible backdrop exposure, sun intensity, and camera EV. Ensure exterior geometry/sky provides plausible horizon contrast. | Blocking windows with opaque blue cards or mistaking sun hot spots for uniform skylight. |
| **Light leaks at corners or partitions** | Check shell enclosure (wall/slab intersections), whether camera-hidden objects also disabled shadows, fill-light include/exclude lists, inverted normals, and GI settings. | Darkening materials to hide geometric light leaks. |
| **Black metals, mirror-like glass, plastic props** | Metals need environment reflections and proper roughness; glass needs thickness, Fresnel IOR, and no coplanar double faces; props need calibrated roughness/bump scale. | Adding extra lamps to fix shader failures. |

## Four-Tier Verification Evidence

Distinguish clearly between four independent evidence levels in every lighting report:

1. **File Readable**: Source images, scripts, and configs opened and checksummed (does not prove host loadability or HDR dynamic range).
2. **API / Interface Usable**: Installed host properties probed, written, and read back (does not prove final visual quality).
3. **Native Render Produced**: Clean export/render from the locked scene/camera/engine with exit code 0 and decoded output image.
4. **Visual Acceptance**: Side-by-side inspection at original/crop resolution confirming material relief, contact shadows, ceiling/window balance, and no unintended artifacts.

## LT-Lite Targeted Checklist

When verifying against an approved reference or design brief, freeze camera, region masks, and visible scope before evaluating binary/count items:

- **Visible Light Apertures**: Identify which fixture IDs are expected to show illuminated cores vs. off/shielded/off-frame fixtures. Verify the exact set of visible IDs and count (e.g., if A and B are specified but B and C illuminate, fail even though the count matches).
- **Window Mullions & Door Frames**: Verify specified vertical frames, handles, and exterior silhouette detail are preserved rather than clipped to solid white.
- **Entrance Sunlight Pools & Floor Texture**: Where soft diffused daylight transitions or preserved floor textures are required, inspect brightness profiles across the mask (excluding tile joints/thresholds) to confirm no unintended hard-clipped white patches erase surface texture.

## Multi-View Suite Consistency

Organize lighting configs hierarchically: `scene -> suite -> view`. Views within the same time-of-day suite must share core material identities, primary HDRI/sun logic, white balance, and display/LUT chain. Do not rotate HDRIs or alter material shaders per camera solely to flatter an individual angle; log explicit camera-exposure exceptions where photographic conditions demand them.

## Using `render_qa.py` for Display-Referred Image Signals

`scripts/render_qa.py` computes deterministic 8-bit RGB code-value statistics (never mutating source files and never issuing aesthetic pass/fail verdicts):

```powershell
python -B -X utf8 ./scripts/render_qa.py review.png --json
python -B -X utf8 ./scripts/render_qa.py review.png --input-space display-referred-srgb --roi 100 100 900 700 --mask mask.png --output review-signals.json
```

- Accepts 8-bit display-referred PNG/JPEG only (explicitly refuses `.exr`/`.hdr`, 16-bit, or declared `scene-linear` inputs).
- Reports per-channel `255` counts, all-channel `255`/`0` counts, `near_high`, `dark_all_channels`, and spatial grid distributions.
- Code-value endpoints are **review candidates**, not proof of overexposure or underexposure (specular bulbs and sky windows legitimately reach 255). Always inspect original/crop images and linear render passes alongside statistics.
