# SketchUp Ruby Safety & Readback

Read before executing native Ruby writes against a SketchUp working copy. Verify methods, classes, and arguments against the installed SketchUp version and active model.

- **Confirm active model and context**: Check `model.path`, verify it matches the intended working copy, and ensure `model.active_path.nil?` (exit component-edit mode) before running batch mutations. When multiple documents are open, verify entity ownership against the target model.
- **Transactions and error recovery**: Wrap writes in a single named operation (`model.start_operation('...', true)`). Avoid nested operations. Commit only after in-memory readback succeeds; call `model.abort_operation` in `rescue`/`ensure` on any failure. Observer callbacks (`AppObserver#onCloseModel`, etc.) should only record state or schedule verified main-thread actions, re-checking document and entity validity before acting.
- **Persistent IDs and full instance paths**: Validate `entity.valid?` before writes and re-locate entities by `persistent_id` or `Model#instance_path_from_pid_path`. Convert SketchUp's internal inches to project millimetres at the I/O boundary; compute world positions using accumulated `InstancePath` transforms rather than local origins or raw bounding boxes.
- **Shared definitions**: Before modifying geometry, face materials, or local child transforms on one instance of a shared definition, verify peer instances and call `make_unique` from outer ancestor to inner target as required, re-acquiring child references by fingerprint at each level.
- **Cold-reopen verification**: Command return status, file existence, and cold-reopen readback are three separate evidence items. Always save a working copy, cold-reopen, and run `dcc-model-preflight` on the reopened dump.

References: [SketchUp Model API](https://ruby.sketchup.com/Sketchup/Model.html) · [Entity API](https://ruby.sketchup.com/Sketchup/Entity.html) · [InstancePath API](https://ruby.sketchup.com/Sketchup/InstancePath.html) · [ComponentInstance#make_unique](https://ruby.sketchup.com/Sketchup/ComponentInstance.html#make_unique-instance_method)

## Targeted Single-Face Material Edit

Use [paint_one_component_face.rb](../scripts/paint_one_component_face.rb) (`SuSingleFaceExample`):
1. Call `SuSingleFaceExample.plan(expected_path: working_copy, instance_id: pid, face_id: face_pid)` to read back exact front/back materials and inspect peer instances sharing the definition.
2. Call `SuSingleFaceExample.apply(..., expected_front: old_name, new_name: new_mat, rgb: [r, g, b])`. The helper calls `make_unique` if peers exist, creates the new material, paints only the target front face, verifies peer materials, back face, and transform remain unchanged, and commits.

## Moving One Nested Sub-Instance in a Shared Component

When parent instances share a definition, a child `persistent_id` repeats across multiple world paths. Use [nested_component_move.rb](../scripts/nested_component_move.rb) (`SuNestedComponentMove`):
1. Call `SuNestedComponentMove.inspect_path(expected_path: working_copy, pid_path: pid_path)` to resolve the full root-to-leaf path via `instance_path_from_pid_path` and verify its world origin in inches.
2. Call `SuNestedComponentMove.move(expected_path: working_copy, pid_path: pid_path, expected_origin_inches: origin, delta_world_inches: delta)`. The helper calls `make_unique` on the parent if peers exist, re-locates the unique child by `[name, definition.persistent_id, local_transform]`, converts the world delta via `root.transformation.inverse`, verifies world origin and untouched siblings/peers, and returns the new `after_path` for subsequent reopen/export.

## SketchUp 2027 Geometry & Procedure Notes

- `Entities#bounds` reads the local bounding box of a collection; transform by full `InstancePath` for world screening and verify against actual faces.
- `Entities#add_copy` copies from source parent local space into target local axes, generating new persistent IDs and potentially splitting faces on intersection — re-verify entity counts, world poses, and IDs afterward.
- `Sketchup::Procedure` separates `control_entities` (inputs) from `definition.entities` (generated geometry); verify registration order by cold-reopening the saved SKP in a separate process and confirming parameter readback and regeneration.
