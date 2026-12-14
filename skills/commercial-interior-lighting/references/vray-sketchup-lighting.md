# SketchUp + V-Ray Interior Lighting Reference

## Core Execution Principles

Always inspect the active SketchUp version, V-Ray extension/core version, scene pages, component instances, and available automation interfaces before editing. Keep fixture pivot axes, internal local offsets, and editable sub-components intact, and audit shared definitions before modifying any light or material.

### Tool Selection by Step

| Task Step | Preferred Execution Path |
| --- | --- |
| Batch test renders, native image comparisons, log scanning | Standalone `vray.exe` from an exported `.vrscene` for deterministic CLI receipts |
| Inspect scenes, components, light instances, transforms, and save/reopen persistence | SketchUp Ruby API on the isolated working copy |
| Inspect or edit supported Asset Editor fields | Verified Asset Editor automation/MCP or Ruby Script Access; verify userdata + kernel sync |
| Interactive safe-frame framing, glazing reflections, real-time lookdev | Native V-Ray IPR or locked-camera test renders; save presets before clearing buffers |

**Editable `.skp` Delivery Gate**:
1. Treat the working `.skp` and its registered external assets (HDRI, IES, `.vrmat`) as the source of truth.
2. Apply confirmed lighting edits to native V-Ray assets and component definitions; verify both Asset Editor metadata and V-Ray kernel properties.
3. **Save, close, cold-reopen, and re-export**: After committing changes in Ruby/UI, save in a separate post-commit callback (saving inside the same commit transaction can leave geometry without persisted V-Ray light assets), reopen the `.skp` in a fresh session, verify active instances and assets, re-export `.vrscene`, and re-render the target view.
4. Clearly tag any look still dependent on external VFB presets or `.vrscene`-only overrides.

## Component-Embedded Editable Fixtures

- **Coordinate hierarchy**: Place housing geometry, visible diffuser faces, and the V-Ray light instance inside the same parent component definition so lights move and rotate with the fixture. For aiming spotlights, place the head and light inside an articulated sub-component. Use `Sketchup::InstancePath#transformation` to compute true world orientation (axis-aligned bounding boxes cannot recover tilted fixture orientation).
- **Light type selection**:
  - **Linear / strip fixtures visible up close**: Match a V-Ray `Rectangle` light to the physical aperture dimensions to produce accurate specular strips and soft shadow falloff.
  - **Conical downlights / accents**: Use `Spot` lights for simple cones, or manufacturer **IES** files (`create_ies_light`) for asymmetric wall-washing and calibrated beam lobes. Check whether model baffles clip pre-measured IES beams.
  - **Cylinder lights**: Use for tubular emitters; verify length, radius, and near/far advanced attenuation on both CPU and RTX backends.
- **Diffuser emission vs. physical illumination**:
  - When approximating light exiting a translucent shade, place the Rectangle light on the emission side of an opaque/transmissive diffuser while preserving anti-glare baffles.
  - Test three isolated states at fixed exposure: (1) diffuser emissive only, (2) physical V-Ray light only, and (3) both active. Check that emissive `Compensate EV` does not cause unexpected GI over-brightening or double reflections in glazing.
  - Control `Invisible`, `Affect Specular`, and `Affect Reflections` independently based on whether the emitter should appear directly in glass or glossy surfaces.
- **Definition sharing & LightMix**:
  - Editing a V-Ray light asset updates every component instance sharing that definition. Audit `ComponentInstance` counts and `Make Unique` when circuits or dimming levels differ.
  - In VFB LightMix, `Individual Lights` inspects per-instance contribution while `Group Instances` merges by asset; `To Scene` writes color/intensity back only for grouped instances.

## CPU vs. RTX Feature Verification (Update 5+)

- **Spot Barn Doors**: On V-Ray 7.50+ for SketchUp, `LightSpot.barnDoor` rectangular beam shaping is supported on **CPU**; RTX GPU rendering may ignore barn-door clipping. When crisp architectural beam cutoffs are required on RTX, model physical barn-door occluders or render via the verified CPU path.
- **Render Channels & Memory**: Monitor GPU VRAM headroom when exporting multi-channel EXRs (e.g., LightMix + Cryptomatte + raw passes); verify frame buffer fallback logs if system memory paging occurs.

## Hot-Spot & Corner Shadow Diagnostics

- **Diagnostic passes**: Inspect `RawLight`, `RawGI`, `Diffuse`, `Reflection`, and `Specular` at the exact native camera resolution before adjusting intensities.
- **Glazing & backdrops**: Audit window glass profile thickness, face normals, coplanar faces, and thin-walled vs. solid refraction. Toggle exterior backdrop cards in isolation to separate sky GI obstruction from reflection artifacts (double images, hazy white veil, mirrored light strips).
- **Dark interior corners**: Cross-check `RawLight`/`RawGI` with `Normals` to distinguish physical light-path occlusion from inverted face normals or overlapping coplanar geometry before adding corrective local fill.

## Replacing Fixtures While Preserving Approved Lighting

1. Inventory existing housings, emitters, suspensions, circuits, and per-view fill lights; mark replaced vs. protected zones.
2. Verify ceiling attachment elevations, beam/MEP clearances, and aperture clearance at original mounting coordinates.
3. Prefer native V-Ray lights created and verified through cold-reopen persistence. When retiring old proxy lights shared on a common layer, deactivate them strictly by target ID to avoid double-lighting when compositing scenes.
