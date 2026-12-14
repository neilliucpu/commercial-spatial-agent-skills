---
name: dcc-modeling-control
description: Model and edit approved commercial architectural assemblies, furniture, and lighting fixtures in SketchUp, 3ds Max, or Blender. Use when fixing finish seam misalignments, seating door/window frames, relocating furniture with coupled neighbors, batch-replacing component variants by ID, or verifying native IDs, construction order, clearances, and shared instances. Construction detail design belongs to commercial-construction-detailing; pre-render scene auditing belongs to dcc-model-preflight.
---

# Modeling Assembly & Host Control

## Quick Reference

| Active Task | Read As Needed |
|---|---|
| White model, rendering, detailing, or handover | Lock delivery profile (`L1`-`L4`), per-view visual weight (`Hero`/`Mid`/`Bg`), `LOG`/`LOI`, and `LOA` per [Construction Order & LOD 350-R](references/construction-order.md). |
| Reference-matched islands, racks, equipment, or fixtures | Verify bearing, tier counts, and bay structure first per the approved asset brief (compare the silhouette, support points and repeated bays against the reference). Fix `RF-1` mismatches before engineering geometry. |
| Lighting effects, exterior views, sun patches, or pure lamp shells | Record lighting evidence per [Lighting QA](../commercial-interior-lighting/references/diagnostics-and-qa.md). Register practical effect lights separately from luminaire shells. |
| Ruby edits in SketchUp | Read [SketchUp Ruby Safety & Readback](references/ruby-safety.md) before modifying working copies. |
| Coupled edits, component IDs, and clearance checks | Follow [Spatial Coordination & Coupling](references/spatial-coordination.md) and [Coupling Rules](references/coupling-rules.json). |

## Scope and Boundaries

- Record active host and version, input file, floor/zone, authorized edit scope, frozen objects, and target deliverable. Preserve existing editable source files; perform local edits on a working copy. Locate assemblies, sub-parts, material slots, and instances by business ID before inspecting host handles and shared definitions. Report file readability, API availability, write-back, cold-reopen readback, and visual acceptance separately.
- Approved construction details execute here. When drawing interpretation or glazing sections are unresolved, verify inputs against approved detail drawings while continuing unaffected zones. Procurement, layout planning, and surfacing belong to the procurement team, the project designer, and [Commercial Material Surfacing](../commercial-material-surfacing/SKILL.md).

## Construction-Order Execution & Verification

1. **Follow construction dependencies**: Establish datum axes and building shell (slabs, beams, structural columns) -> lay out partitions, wall ends, and rough/finished clear openings -> install frames, tracks, fixed glazing, and operable leaves once backing and ceiling interfaces are confirmed -> add finishes, millwork, furniture, and fixtures. Tag each component with its construction stage and basis (`drawing/measured`, `image-inferred`, `grid-assumed`, or `pending`). Never guess or bridge frames across solid party walls vs. glazed partitions.
2. **Use real units, business IDs, and controlled instancing**: Keep real-world dimensions, stable `business_id` / composite `(uid, sub_id)` keys, parent assemblies, and editable sub-parts. Reuse verified vendor models where available. Use instanced definitions for identical repeated parts that must evolve together; verify geometry, tags, parents, material slots, UVs, floor contact, and orientation.
   - Before batch-instancing scripted or generated modules, validate one representative instance in the host (faces, spans, bearing, closed solids where required, and silhouette readability in target views).
   - Before editing any shared geometry, material, or luminaire definition, trace all affected instances and camera views; isolate target occurrences (`make_unique` / independent copy) whenever impact exceeds the authorized scope.
   - For Hero storefront fascia and signage, measure fascia/lettering envelopes, aspect ratios, and H/V center offsets under one elevation datum prior to lighting, saving native readback evidence for lighting handoff.
   - Organize native scenes per [Construction Order & Host Organization](references/construction-order.md#native-model-organization): in SketchUp, group structural beams, walls, and ceilings per floor/zone into named parent groups containing individually editable members; in 3ds Max, preserve independent nodes on named Layers with Groups for coordinated sets; in Blender, organize by named Collections and custom properties.
   - Model physical reveals and micro-bevels only in Hero views, close-ups, and specified detail zones per approved seam widths/depths; simplify distant/high-elevation surfaces.
   - Align finish seams against approved control lines, elevations, and wall-floor/wall-ceiling fold pairs first; once geometry passes, hand off to [Commercial Material Surfacing](../commercial-material-surfacing/SKILL.md) to verify UV phase, grain direction, scale, and break modes.
3. **Resolve clashes zone by zone**: Locate both colliding objects and exact clearance; verify move-in, swing, and operating envelopes while keeping frozen originals intact. Enforce cumulative displacement limits per [Spatial Coordination](references/spatial-coordination.md).
4. **Save, cold-reopen, and read back**: Reopen the saved copy and read back units, geometry, connections, materials, and untouched regions by stable ID. Command success, file existence, and cold-reopen readback are three separate evidence items.

## Coupled Edits & Preflight Handoff

1. Sync `assembly_id`, `host`, `rest_on`, and `companions` in `scene-registry.json` and native instance attributes while preserving business IDs.
2. Before editing, run `impact` in [dcc-model-preflight](../dcc-model-preflight/SKILL.md) to union registered relations, parent/child hierarchies, and old/new/swept bounding-box neighbors.
3. Assign every impacted candidate an explicit disposition (`follow`, `reseat`, `remove`, `add`, or documented `keep`). Halt the batch if any candidate lacks a disposition.
4. Verify coupled roles per [Coupling Rules](references/coupling-rules.json): beams with supports/ceilings/hangers; light fixtures with cable trays/hangers/emitters/circuits; cabinets with shelves/displays/per-shelf strip lights; doors and windows with frames/tracks/skirting/swing clearances; tables with props/equipment/aisle clear widths.
5. Execute one consolidated native batch, save and cold-reopen, and run `reconcile` in [dcc-model-preflight](../dcc-model-preflight/SKILL.md) to verify planned vs. applied vs. cold-verified counts and `unauthorized == []`.
6. Before formal modeling handover, run full-scene `dcc-model-preflight` on the current model SHA with `P0 = 0` and `UNCHECKED = 0`.
