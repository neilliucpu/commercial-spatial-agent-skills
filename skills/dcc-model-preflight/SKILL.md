---
name: dcc-model-preflight
description: Audit native SketchUp, 3ds Max, or Blender scene dumps and verify model edit scopes before rendering. Use when checking pre-render models for floating objects, wall/entity clashes, missing materials, orphan supports, out-of-scope edits, walkthrough collisions, aperture clearances, or post-edit coupling. Camera test-render orchestration, render settings, and job submission belong to commercial-render-output-grading.
---

# Commercial Spatial Model Preflight

For SketchUp walkthroughs, circular window trims, and model replacements, verify exported instances, opening centers/edges, camera paths, and texture dependencies per [Scene Coverage](../commercial-render-output-grading/scripts/scene_coverage.py). For still frames whose camera starts outside a wall or uses aggressive near-clipping, establish an interior camera first. After geometry normals pass, verify material bump and reflection separately.

Establish the approved audit scope and basis before scanning. Use the current targeted revision or approved brief for local edits, and the project style guide for full-set design acceptance. Record bearing/mounting relationships, change scope, cameras, and input model revisions. Building shell, primary structure, and rough-to-finished clear openings come first; frames, tracks, ceiling interfaces, and finishes follow. Approved drawings, site measurements, and vendor specifications take priority. If design intent is missing, mark dependent checks as `UNCHECKED`.

On projects with controlled object references, engineering geometry, and lighting, lock required instances and per-view scopes first. When references exist, verify the `RF` skeleton before applicable `R1`-`R4` rules; sign off lamp openings, window frames, and sun patches separately on the lighting card. Commercial extensions enter the standard `scan`/`gate` pipeline per [Stage and Receipt Contract](references/preflight-contract.md#commercial-objects-and-view-acceptance); keep single-object diagnostics separate from formal render jobs.

For SketchUp projects with continuous finishes, trims, countertops, or door/window openings, build an independent checklist from walls, columns, openings, and reference images. Record each elevation, return, opening, and elevation band. Compute coverage from actual face loops per [SU Finish Continuity](references/preflight-contract.md#su-finish-continuity). Account for completely missing components as well. Sloped/curved surfaces, internal solid intersections, and occluded faces require separate verification; local diagnostic results apply only to the listed scope.

## Background Export

Use the verified non-interactive entry point for the active host:
- SketchUp: load `scripts/audit_su.rb` and call `DCCModelPreflightSU.export(model, out_dir)`
- Blender: run `scripts/audit_blender.py`
- 3ds Max: run `scripts/audit_max.py`

Save a working copy and reopen/read back via the native interface before exporting. Reconcile newly created instances once per host ownership rules. Normalize colors and lengths to effective materials and millimetres, and transform points/axes using full world matrices.

The exporter reads native data; Python adjudicates. One scene uses one `scene-dump.json`, deduplicating meshes by native definition. Export objects, visible face coverage counts, SHA-256 hashes per mesh and asset, hierarchy, world transforms, materials, and lights. Record IDs of unsupported host entity types. Real triangles, front/back materials, inherited bindings, UVs, and light instances take priority over display names. See [Host Interface and Evidence Contract](references/preflight-contract.md).

When preflight must audit effective material slots for Blender, SketchUp, or V-Ray, capture native slot readbacks and archive them with the stage evidence.

## Two-Stage Acceptance

1. Run `python -B scripts/preflight.py scan --scene scene-dump.json --audit audit.json --out <review_dir>`. Read `model-check.json` and `model-check.md`. The three result states are `PASS`, `FAIL`, and `UNCHECKED`. Retain applicable object counts, locators, measured values, and sources for each row, and document reasons for empty scopes. When same-revision full-scene screening confirms zero applicable objects and zero native defects, record `PASS` with `scope_count: 0`. Missing basis, missing data, or unscreened scopes block as `UNCHECKED`.
2. In native review views, verify fixture mounting and supports, display shelf bearing contacts, wall/floor/ceiling finish orientation against drawings. Before photoreal rendering, use host-generated lightweight views or provably same-revision view captures. An independent reviewer records observations, cameras, image sources, objects, and 3D positions; visual findings merge into the same gate. Fill missing views before re-checking.
3. Approved SketchUp + V-Ray local test renders verify actual dependencies, target objects, and views per [Render Purpose Routing](../commercial-render-output-grading/SKILL.md), preserving diagnostic raw images. Shared formal render submission uses [Formal Still Jobs](references/preflight-contract.md#formal-still-jobs). Run `gate --stage render --job render-job.json --view <view_id> --out <approval_dir>` to obtain `render-approval.json`, then submit via the registered host adapter. All 13 geometry scans and applicable specialized checks must pass with `P0 = 0`, and rounds requiring reconciliation bind their ledger to the same job. Without a job spec, `gate --stage render --scene scene-dump.json --audit audit.json --out <review_dir>` runs read-only model checks.
4. Shared formal job delivery runs `gate --stage deliver --job render-job.json --visual visual.json --out <delivery_dir>` to verify all job views. Same-revision visual receipts may reference lightweight previews while the backend verifies raw and review image SHA-256, aspect ratio, and pixels. Prior-round findings chain forward via `audit.previous_check` bound to the job; the same `MC-` ID closes only with fresh measurements and matching fresh imagery. Exit code `2` indicates a blocker.

Project-specific SketchUp + V-Ray production entry points follow [Legacy Compatibility and Independent Visual Review](references/preflight-contract.md#legacy-compatibility-and-independent-visual-review) for saved models, full-scene evidence, and per-view acceptance.

For new deliverables, approved hierarchy cleanups, or local edits affecting groups, Tags, Layers, Collections, or shared instances, save, cold-reopen, and export per [Native Model Organization](../dcc-modeling-control/references/spatial-coordination.md). Provide same-revision project expectations and run organization checks inside `scan` and `gate`. Jobs requiring organization verification pass `--require-organization`. Reports preserve object locators, actual values, and expected values. See [Independent Organization Check](references/preflight-contract.md#independent-organization-check).

## The Thirteen Criteria

| Criterion | Measurement Requirement |
|---|---|
| `support` (Floating) | Check actual bearing surfaces; non-suspended, non-wall-mounted, non-design-floating clearances > 2 mm fail. |
| `clash` (Wall/Solid Penetration) | Furniture/frames penetrating walls, columns, or other furniture > 3 mm fail. Bounding boxes screen candidates only; real openings, intentional embeds, and bearing contacts require drawing basis. |
| `finish` (Continuous Surface Mismatch) | Check front/back effective materials and colors across each continuous finish; reveals, material transitions, and top/bottom trims follow the finish schedule. |
| `material` (Missing Material/Textures) | Read front/back of visible faces, inherited materials, gray placeholders, every active texture slot, and proxy render semantics. Approved gray finishes reference material samples. |
| `coplanar` (Coplanar Overlap) | Distinguish point, shared-edge, and interior solid contact from non-zero-area coplanar face overlap; record exact face IDs, overlap area, and position. |
| `duplicate` (Duplicate Objects) | Screen coincident instances by world position, orientation, real geometry, and scale. Repeated components placed at distinct locations are verified against instance layout. |
| `scale` (Dimensional Scale) | Measure door clear opening, table height, seat height, and minimum aisle clear width against approved drawings/site standards; log locations and ranges. |
| `direction` (Orientation & Grain) | Wood grain follows actual UVs and source texture grain direction; doors, furniture, and signage verify usage orientation, swing envelope, and mirror state. |
| `outside` (Out of Room/Bounds) | Check against true room or building boundary minus openings; exterior scenery and intentional exterior elements require documented basis. |
| `placement` (Post-Edit Reseating) | After moving furniture, tables, or shelves, re-verify bearing surfaces and penetration for every supported object and adjacent solid. |
| `orphans` (Orphan Supports) | Verify cable trays, hangers, emissive faces, and light instances against host IDs, geometry, and circuits. Trace stale remnants and broken host refs; shared providers keep remaining active consumers. |
| `shelf_light` (Per-Shelf Strip Lighting) | Determine required lit shelves from project basis; verify strip presence, active emission, position, direction, and span coverage per shelf. Missing strips on required shelves fail. |
| `scope_change` (Out-of-Scope Edits) | Diff instances, transforms, meshes, materials, and assembly relations between baseline and cold-reopened models. Shared definitions affecting peer instances count as actual changes. |

For large SketchUp scenes with light leaks, cross-room material errors, or abnormal fixtures, supplement native seam/solid checks with [Scene Coverage](../commercial-render-output-grading/scripts/scene_coverage.py) on exported face slots and light-blocking sections.

## Change Coupling, Reconciliation, and Budgets

- Register `assembly_id`, `host`, `rest_on`, and `companions` on instances. Run `impact --scene scene-dump.json --target <id> --relations relations.json --proposed proposed.json --out impact.json`. Union old position, new position, swept envelope, parent/child tree, registered inverse links, and spatial neighbors. See [Change Coupling Rules](../dcc-modeling-control/references/spatial-coordination.md).
- Assign each candidate `follow`, `reseat`, `remove`, `add`, or documented `keep`; `plan --scene before-scene.json --impact impact.json --actions actions.json --out batch.json` freezes `N` actions and expectations. Round 2 passes `--previous prior-ledger.json`. Run the native background batch, save a new copy, and export. SketchUp can use [Batch Placement and Face Material Assignment](scripts/apply_su_batch.rb).
- `reconcile --scene after-scene.json --batch batch.json --receipt native-receipt.json --out ledger.json` outputs planned, applied, verified, unfinished counts, and unauthorized IDs. Rows track `OPEN -> FIXED_PENDING_REVIEW -> FIXED_VERIFIED`. Native execution success still requires cold-reopen verification against `expect`. Unfinished and unauthorized items enter the gate.
- Native change batches, per-issue retries, and P2 allowances follow project round budgets. At budget exhaustion, retain P0 coordinates, evidence, and open items. Minor P2 props/plants may remain documented if engineering and framing are unaffected. Confirmed severe structural, orphan, material, or lighting defects are P0. Mandatory missing evidence stays `UNCHECKED` and blocks dependent actions; limited waivers on commercial rows preserve true `UNCHECKED` status per contract. Even when a gate passes, list any deferred P2 items.
- Delivery references the active style lock or approved brief/revision ID, documenting compliance, deviation locations/reasons, and current-zone verification.

Run `python -B scripts/selftest.py` and `python -B scripts/commercial_selftest.py` to verify closed-loop pass, missing-item, floating/clash, orphan tray, missing shelf light, finish mismatch, visual blocker, stale receipt, and commercial contract regressions. Requires Python 3.9+ and Pillow for visual evidence decoding.

## Blender Single-Mesh Local Diagnostics

When object name, source file hash, and exact edge/face indices are required on an individual Blender mesh, inspect the raw mesh data with 3D Print Toolbox metrics (non-manifold vertices, short edges, degenerate faces, signed volume). Single-mesh checks cover the un-evaluated mesh only; modifiers, shape keys, and instancing require evaluated geometry checks. Inter-object contact always requires multi-object sampling rather than assuming single-mesh cleanliness implies assembly pass.

`Zero Edges` depends on local thresholds: inspect `native.short_edges` first to separate true zero-length edges from short edges under the object transform and scene units. Count `duplicate_coordinate_count` only when short edges, open boundaries, or multiple connected components exist. When suspecting curve seams, rebuild indices by exact coordinates on a duplicate only, verify face-corner positions, and re-test without auto-welding source meshes.
