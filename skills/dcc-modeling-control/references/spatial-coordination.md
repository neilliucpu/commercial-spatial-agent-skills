# Spatial Coordination, Change Coupling & Native Evidence

## Change Coupling Workflow

Maintain `assembly_id` (assembly group), `host` (mounting host ID), `rest_on` (bearing support ID), and `companions` (coupled companion IDs) in both `scene-registry.json` and native instance attributes.

1. **Before editing**: Run `impact` via `dcc-model-preflight`:
   `python -B ../dcc-model-preflight/scripts/preflight.py impact --scene scene-dump.json --target <id> --proposed proposed.json --out impact.json`
   `impact` unions registered forward/reverse relations, parent-child subtrees, old/proposed/swept `bounds_mm` neighbors (within 3 mm), and `dependent_roles` from [coupling-rules.json](coupling-rules.json).
2. **Disposition every hit**: In `actions.json`, assign each candidate `follow`, `reseat`, `remove`, `add`, or documented `keep` (with drawing/measurement basis). When parent assemblies translate children automatically, mark child motion explicitly and verify world coordinates to avoid double-translation.
3. **Freeze, execute, and reconcile**:
   - Run `plan` to emit `batch.json` (`dcc-batch/1`) pinning `baseline_fingerprints` and retry budgets (`1` attempt for minor `P2`, `2` for `P0`).
   - Execute one native transaction on a working copy, save, cold-reopen, and re-export `scene-dump.json`.
   - Run `reconcile` to produce `ledger.json` (`dcc-ledger/1`), verifying planned vs. applied vs. cold-verified rows, `unfinished == 0`, and `unauthorized == []`.
   - Unaffected objects on `support`, `clash`, `coplanar`, `scale`, or `placement` may reuse baseline measurements only via a verified `dcc-local-evidence-reuse/1` index binding the identical `approved_basis` and baseline fingerprints.

### Role Coupling Verification Matrix

| Trigger | Coupled Objects | Cold-Reopen Acceptance |
|---|---|---|
| Beam moved or resized | Bearing supports, wall ends, upper infill, ceiling interface, hangers | Verify actual bearing faces, anchors, or approved detail sections at old and new poses. |
| Light fixture moved, swapped, or deleted | Cable trays, hangers, emitters, emissive faces, lighting circuit | Check for orphan trays/hangers at old location; confirm shared providers retain active consumers. |
| Cabinet moved, resized, or shelves edited | Shelves, display props, per-shelf design strip lights | Verify per-shelf bearing, prop heights, and `shelf_receivers` coverage; document unlit shelves. |
| Door/window moved, resized, or re-handed | Wall host, opening, frame/track, glass/leaf, skirting, trims | Measure finished clear width/height from native faces, frame anchorage, and full swing/slide clearance. |
| Table moved, swapped, or height-adjusted | Tabletop props/equipment, aisle boundaries | Verify tabletop bearing, orientation, edge margins, and minimum aisle clear width before/after. |

### Single-Panel Finish Seam Edits

When editing an individual finish panel adjacent to a tracked seam:
1. Locate the panel by composite `(uid, sub_id)` key and full native `instance_path`; check for shared definitions.
2. Screen neighbors with `--audit audit.json --seam <uid> <sub_id>` in `impact` to include opposite-lip panels, wall-floor/wall-ceiling fold pairs, trims, and keepouts.
3. Verify edge endpoints, adjacent faces, and fold stations in project millimetres after cold reopen; hand off UV phase/direction/scale witnesses to `commercial-material-surfacing`.

## Normalized Spatial Relations Contract

For furniture/zone layout validation in metres (`Y-up / XZ`), [validate-relations.mjs](../scripts/validate-relations.mjs) evaluates a read-only JSON scene graph using convex SAT overlap and measured edge anchors:

- **Graph fields**: `unit: "m"`, `axis: "Y-up/XZ"`, `objects[]` (with `pose`, `baselinePose`, `bounds`, convex `footprint`, `yRange`, `axis`, `anchors`, `materialBindings`), `relations[]` (`gap`, `collision`, `facing`, `parallel`, `seatEntry`), `materials[]`, `assets[]`, `proposals[]`, and `pipeline`.
- **Cumulative displacement policy (`classifyMove`)**: Measures displacement against the accepted `baselinePose` (not the previous micro-step) normalized by local `bounds.width` and `bounds.depth`. Moves `<= 20%` (`rho <= 0.20`) without dimension, purpose, zone-crossing, elevation, or constraint changes classify as `auto`; larger or constrained changes require `review`; locked/frozen or unmeasured objects return `blocked`.
- **Luminaire & Pipeline integrity**: Validates luminaire `targetId`, `evaluatedTargetRevision`, unified `parentId` across `bodyIds`/`emitterIds`/`lightIds`, `maxLights` budget, data-map color spaces (`"data"` vs. `"sRGB"`/`"Linear-sRGB"`), non-synthetic unmodified HDRIs, and single tone-mapping/output-encoding passes (`== 1`).

Run `node --test scripts/validate-relations.test.mjs` to verify relation and move-policy regressions.

## Native Inspection Basis (SketchUp, Max, Blender)

- **SketchUp**: Accumulate transforms along `InstancePath`; convert internal inches to millimetres only at export. Read `su-face-evidence/2` per-face bindings and three-point `uvq` samples (`|q| > 1e-12`). For suspicious dark inside corners, inspect edge/face PIDs, Soft/Smooth flags, local vs. world dihedral angles, and negative transform determinants (mirrored instances).
- **3ds Max**: Evaluate modifier stacks at the target `frame_ticks`, convert System Units to world millimetres, and extract map-channel face corners from active sub-materials. Use `xView` to screen candidate overlaps/normals before full-scene export.
- **Blender**: Evaluate on the target `Scene`, `View Layer`, frame, and `RENDER` dependency graph (`evaluated_depsgraph_get()`), transform vertices by `matrix_world`, resolve shader node `Mapping` -> `UV Map` inputs for face-corner UVs, and always release temporary meshes via `to_mesh_clear()` in a `finally` block. Active session readbacks locate live edits (PID, `is_dirty`, active depsgraph), while formal gate evidence always comes from cold-reopened saved `.blend` files.
