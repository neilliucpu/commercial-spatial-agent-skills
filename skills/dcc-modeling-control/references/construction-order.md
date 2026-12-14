# Construction Order, LOD 350-R & Host Organization

## Construction Dependency Sequence

Model and audit architectural assemblies strictly in physical build order:

1. **Shell & Primary Structure**: Structural slabs, beams (including roof beams), and columns (`datum`, `drawing/measured` basis).
2. **Partitions & Rough/Finished Clear Openings**: Interior partitions, wall ends, and full-span door/window openings. Confirm whether adjacent openings are separated by solid party walls or glazed partitions strictly from project drawings and site measurements.
3. **Frames, Tracks & Glazing**: Door/window frames, sliding tracks, backing/headers, ceiling interfaces, fixed glazing solids, and operable leaves.
4. **Finishes, Millwork & Fixtures**: Wall/floor/ceiling finish panels, baseboards, reveals, custom cabinetry, loose furniture, lighting fixtures, and equipment.

Tag every registered component with its construction stage and evidence tag (`drawing/measured`, `image-inferred`, `grid-assumed`, or `pending`).

## Delivery Profiles (`L1`-`L4`) & Visual Tiers

Lock the four tracking axes before modeling:
- **Delivery Profile (`delivery_profile`)**: `L1` (Layout / Massing), `L2` (Commercial Rendering), `L3` (Construction Detailing / Ordering), `L4` (Stage Inspection / Handover).
- **Visual Weight (`visual_tier`)**: Per `(uid, sub_id, view_id)` weight (`Hero`, `Mid`, `Bg`) with rationale and framing coverage. Occlusion, reflections, focal length, and close-ups override raw distance screening.
- **LOG x LOI**: Geometry depth `G1` (placeholder) -> `G2` (envelope) -> `G3` (measurable interfaces) -> `G4` (specified detail); Information depth `N1` (name/use) -> `N2` (candidate spec) -> `N3` (specified product sheet) -> `N4` (as-built/O&M).
- **LOA**: Per-measurement location, datum, tolerance, reviewer, and evidence (keep in-model measurements distinct from site measurements).

| Profile | Mandatory Geometry, Attributes & Docs | Deferrable & Blocking Scope |
|---|---|---|
| `L1` Layout / White Model | Scope, coordinate frame/units, known boundaries, envelope sizes, aisles, swing envelopes, assumed sources | Secondary materials, bevels, SKUs, ceiling framing may defer. Missing clearance basis marks that layout check `pending`. |
| `L2` Commercial Render | Frozen cameras & tier weights, applicable `M01`-`M13` rules, approved products/equivalents, current model & textures, geometry self-check, raw views & required crops | Low procurement depth (`N1`/`N2`) allowed. Missing Hero products (`MISSING`/`__PLACEHOLDER`), missing detail geometry, or stale evidence block rendering. |
| `L3` Detailing / Ordering | Trade drawings & revisions, rough-to-finished clearances, datums, vendor details, bearing & swing clearances, verified site measurements for ordering | Missing site measurements may produce `pending` detail sheets labeled *"Not for procurement/fabrication until site-verified"* without blocking `L2`. |
| `L4` Inspection / Handover | Issued scope & revision, inspection/test receipts, product submittals, change log, open punchlist owners & sign-off conditions | Unclosed mandatory items block sign-off; formally accepted waivers remain explicitly listed. |

### Tier Minimums

- **Hero / Detail Nodes**: True thickness, full silhouette, key divisions, actual bearing contacts, visible hardware, reveal seams, and UV alignment.
- **Mid**: Visible outer contours, primary thickness, major reveals, and floor/ceiling mounting relationships; micro-bevels may simplify unless entering a close-up.
- **Bg**: Correct primary silhouette, proportion, placement, reflections, and occlusion; small hardware and millimetre reveals may simplify.

## Approved Geometry & `L2` Defaults

When no project-specific section/detail approval exists at `L2`:
- **Visible solid external edges**: Use effective minimum section thickness `t`: for `t >= 10 mm`, use `1.5-3.0 mm`; for `4.5 <= t < 10 mm`, use `1.5` to `min(3.0, t/3) mm`; for `0 < t < 4.5 mm`, try `t/3` tagged `[DEFAULT-L2-THIN]` (check opposite face clearance, silhouette, and highlights; reduce if conflicting). Unknown thickness or `L3` fabrication requires verified section data.
- **Cabinet door / drawer reveal (`[DEFAULT-L2]`)**: `2.0-3.0 mm` (nominal `2.5 mm`), unless an approved seam tolerance (e.g., `4.0 +/- 0.3 mm`) applies.
- **Tile / stone joint (`[DEFAULT-L2]`)**: `1.5-2.0 mm`.
- **Verticals (`R4`)**: For cameras approved to preserve verticals, projection deviation `<= 1.0 deg` across two known world verticals.
- **R3 Relation Classification**: Classify every pair as `support` (bearing gap `<= 2 mm`), `clash` (unwanted penetration `<= 3 mm`), `design_gap` (approved seam interval), or `allowed_embed` (approved housing/channel embed depth).

## `M01`-`M13` Object Rules & `R1`-`R4` Gates

| Rule | Scope | Core Modeling & Verification |
|---|---|---|
| `M01` | Walls & Columns | Model true wall thickness, finish faces, beam soffits, wall ends, and closed openings; verify plan/section datums. |
| `M02` | Doors, Windows & Glazed Partitions | Separate rough opening, finished clear opening, frame, track, fixed glass (`>= 5 mm` where applicable), and operable leaf + 3D hardware; verify clear opening, embed depth, and full swing sweep. |
| `M03` | Wall Finishes & Skirting | Module divisions, physical reveals, and wall-floor/wall-ceiling fold stations; verify seam lip/depth and fold pairing. |
| `M04` | Floors & Transitions | Model finished floor elevation (`ffl_z_mm`), tile/stone module joints, divider strips, and threshold transitions. |
| `M05` | Ceilings, Coves & Exposed Soffits | Model soffit thickness, true U/L light coves with light baffles (never flat planes), hangers, and MEP clearances. |
| `M06` | Cabinetry & Display Fixtures | Separate doors/drawers (`>= 18 mm` where applicable), end panels, counters, toe-kicks, brackets; verify `RF` skeleton, bearing, and swing envelopes. |
| `M07` | Stairs, Ramps & Railings | Treads, landings, handrails, stanchion bases, and floor anchors. |
| `M08` | Loose Furniture (`CHR`/`SFA`/`TBL`) | Verified product or approved equivalent models for `L2+` Hero/Mid; verify `business_id`, license, `RF` skeleton, seat height, and floor `support`. |
| `M09` | Luminaires & Visible MEP (`LGT`) | Detailed fixture bodies with hangers, tracks, brackets, or recessed trims anchored to physical structure. |
| `M10` | Commercial Equipment & Sanitary (`EQP`/`CLD`/`SAN`) | Accurate operation faces, glass doors, internal shelf coves, valves, and service connections. |
| `M11` | Greenery, Packaging & Props (`PLT`/`PKG`/`PRP`/`TEX`) | Realistic foliage crowns, thick planters/soil, open wire baskets, upright packaging, and valid `proxy` references. |
| `M12` | Materials & UVs | Real millimetre texture scale, grain direction, phase, and PBR slots; verified via raw and 1:1 crop renders. |
| `M13` | Exterior Scenery & Entourage | Proportion, occlusion, reflection control, and valid proxy links. |

- **R1**: Trace every required view item to native instance, source file, SHA-256, transform, and effective materials (`MISSING` / placeholder Hero assets fail).
- **R2**: Measure section bevels, reveal widths, solid thickness, and front/back faces.
- **R3**: Classify `support`/`clash`/`design_gap`/`allowed_embed`, measure actual gaps/penetrations, swing sweeps, and load paths.
- **R4**: Verify frozen camera projection, FOV, aspect ratio, crop, and vertical alignment.

## Native Model Organization

- **SketchUp**: Create one named Group per floor/zone for structural beams, walls, and ceilings, keeping individual members editable inside; separate structural slabs from floor finishes. Keep raw `Edge` and `Face` entities on the default Tag (`model.layers[0]`) — assign non-default Tags only to Groups/ComponentInstances. Reopen saved files to verify `Page#layers`, `use_hidden_objects?`, `use_hidden_geometry?`, and `make_unique` isolation on shared definitions.
- **3ds Max**: Keep independent nodes organized on named Layers; use Groups for coordinated selection/movement and restore closed state after inspection. Distinguish true instances (`InstanceMgr.GetInstances` / `areNodesInstances`) from copies, storing `business_id` in user properties.
- **Blender**: Organize by floor/category Collections (`obj.users_collection`), verify shared meshes via `obj.data` and Collection Instances via `instance_collection`, store `business_id` in custom properties, and audit both viewport (`visible_get`) and render (`hide_render`, LayerCollection `exclude`) visibility.
- **Three.js / glTF**: Preserve `business_id` in `node.extras` / `Object3D.userData`, trim empty wrapper nodes, and document `EXT_mesh_gpu_instancing` mappings.

Always save, cold-reopen, export `organization`, and validate with `dcc-model-preflight` `--require-organization` when modifying scene hierarchy, Tags/Layers/Collections, or shared definitions.
