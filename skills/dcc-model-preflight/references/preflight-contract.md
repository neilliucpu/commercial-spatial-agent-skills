# Evidence and Command Contract

Paths accept either absolute paths or paths relative to the JSON file that references them. Images, triangles, measurements, plans, and models are bound by full-file SHA-256 digests. Units are millimetres (`mm`), degrees (`deg`), and square millimetres (`mm2`). JSON Pointers follow [RFC 6901](https://www.rfc-editor.org/rfc/rfc6901). Do not treat an execution receipt as an object measurement.

## Commercial Objects and View Acceptance

The 13 geometry criteria, organization check, and job gates retain their existing entry points. On jobs with commercial asset or lighting scope, bind the frozen `dcc-commercial/1` contract as `{path, sha256}` in `scene.commercial` or `audit.commercial`. Enumerate required objects and views from the approved manifest before joining observations so missing Hero assets or lamp openings cannot vanish from the denominator. Legacy geometry-only jobs continue under the original contract.

| Stage | Consumed Evidence and Scope |
|---|---|
| `diagnostic` | Frozen model and object scope; structural comparisons, bindings, and image observations each retain evidence. Single-object diagnostics fail back to specific fields without blocking unrelated work. |
| `render` | Latest model, active instances, required objects for the view, approved object cards, and applicable `RF`/`LT-A`/`LT-lite` diagnostic receipts. Proxies verify source file, transform, and effective materials. Only diagnostic images are required at this stage. |
| `deliver` | Also verifies all views in the current job, formal raw renders, applicable Hero 1:1 crops, output pipeline, and independent `dcc-visual/1` visual inspection. Multi-view coverage matches the job's bound view list. |

Run `python -B -X utf8 scripts/commercial_checks.py --model MODEL --contract CONTRACT.json --stage diagnostic --out RECEIPT.json`. `preflight.py scan` accepts `--commercial PATH`, while formal `gate` verifies the contract fingerprint pinned in `audit` or `scene`. Jobs with commercial scope must pass `--require-commercial`; missing contracts fail closed. Contract questions freeze `business_id`, `view_id`, `field`, and dependencies independently of candidate answers, referencing `dcc-commercial-observations/1` raw observations. Manual or native readbacks must trace to same-revision evidence; filenames or hand-typed `PASS` strings cannot substitute for valid observations. Output records use `dcc-commercial-check/1`.

Individual fields may use `applicable: false` with `applicability_reason` to record visibility exclusions. Exempting an entire `RF-1`/`2`/`3` or per-view `LT-A`/`LT-B` rule requires `scope_exclusion` binding `scope` (`entire_rule` for RF, `entire_view_rule` for LT), `business_id`, `view_id`, `rule`, `stages`, `approval_id`, `signed_by`, `revision`, `reason`, and `source: {path, sha256}`. Signed exclusions exempt only the specified scope while keeping the underlying row `UNCHECKED`.

| Status / Disposition | Evidence and Handling |
|---|---|
| `PASS` | Supported by same-object/view input evidence and frozen acceptance criteria. |
| `FAIL` | Reproducible conflict or confirmed missing required item. Routes to `RF`, geometry, lighting, or output owner. |
| `UNCHECKED` | Unmeasured, dependency/version mismatch, occluded, conflicting readings, or insufficient evidence. Mandatory rows block dependent actions. `0` and `false` are valid measured values; unknown values must be `null`. |
| Not Applicable | Requires explicit approved basis and scope; preserve denominator exclusion reasons. |
| Limited Waiver (`L2`) | Attempt same-revision alternative evidence first. Conditional authorization requires an authorized signer scoped to object + view + stage + field, with `unknown_reason`, `remaining_risk`, `allowed_use`, `expires_on`, `retest_due`, `retest_owner`, `signature_evidence`, and `compensating_evidence`. Status stays `UNCHECKED`; only `action_blocked` clears. Never overrides known `FAIL`, license/file-safety/asset clearances, or L3/L4 site measurements. |

When changing fixture positions, light groups, effective materials/proxies, display chains, boards, or cameras, trace dependencies and re-verify affected rows. After any mismatch in frozen `reference`, `camera`, `scene`, `job`, `output`, or native evidence, only ranges re-verified at the current revision recover. Transcoding or VFB edits require re-verifying delivered look; parameter readbacks alone do not prove final pixels.

`RF` questions, tiers, and family reuse follow the approved asset brief (compare the silhouette, support points and repeated bays against the reference); `LT-lite` groups follow [Lighting QA](../../commercial-interior-lighting/references/diagnostics-and-qa.md). Uncalibrated pilot metrics (count +/-20%, IoU, Delta E, core/pool ratios, whole-frame statistics) stay `observation_only` and do not gate releases.

### Project-Pinned Framing and Assembly Checks

When a project explicitly requires orthographic framing, flush trim joints, signage layout, or targeted illumination, register object/view targets, applicable stages, approved criteria, and required evidence in locked project inputs, then link same-revision native readbacks and matching view renders:

| Project Requirement | Rule and Mandatory Evidence |
|---|---|
| Flush wall & frame alignment | `R4` records wall normal, camera orientation, eye point, side margins, and final renderer projection, FOV convention, aspect ratio, and crop. |
| Wall-column interfaces | `RF-2` segments contact edges and actual reveal widths/clearances at wall/column transitions against native plans/sections and approved basis. Render closure and construction joints retain separate evidence. |
| Storefront signage layout | `RF-2` records fascia and lettering envelopes, target aspect ratios, and H/V center offsets under a unified elevation datum prior to lighting, verifying representative native assembly against approved layout. |
| Targeted illumination & lamp openings | `LT-A` records active lights, materials, primary ray hit, and target surface. `LT-B` evaluates lamp opening and target surface separately from raw renders, with crops spanning the full visible light path. |

## Scene and Geometry

`scene-dump.json` uses schema `dcc-model-preflight/1` with `host`, `units` (`"mm"`), `model: {path, sha256}`, `objects`, `materials`, `lights`, `meshes`, and `coverage`. `object.id` is a stable full instance path, `parent` is the parent path, `mesh` is the definition key, `world` is a row-major 4x4 local-to-world matrix with translation in indices `3, 7, 11` in `mm`, and `bounds_mm` is `[[min_x, min_y, min_z], [max_x, max_y, max_z]]`. `visible` uses native effective visibility. Empty groups, engine lights, and proxies retain identities. Record actual host version.

Each mesh entry requires `path`, `sha256`, and `format`, plus native counts such as `faces` and `visible_faces`. JSONL `jsonl-triangles-v1` stores `face`, `xyz` (3 local vertices), `front`/`back`, optional UV, and visibility; multiple triangles may reference one native face. SketchUp `skp-mesh-v1` stores per face little-endian `int64` PID, `int32` visible flag, `int32` triangle count, followed by 9 `float32` local millimetres per triangle. Output one stream per definition; apply world transforms at instances. Optional per-face binding and UV sidecars record their own SHA-256. Effective textures record readable slot files or extracted bytes and SHA-256. Missing data stays `UNCHECKED`.

`coverage` records `native_objects`/`exported_objects`, `native_visible_objects`/`exported_visible_objects`, `native_visible_face_occurrences`/`exported_visible_face_occurrences`, `native_unique_faces`, and `unrepresented_ids`. Evaluators independently inspect sidecars to verify face counts, unique definition counts, and visible occurrences. Evaluated sidecars sharing one native source may record `native_geometry_id`.

## Specialized Measurements

`audit.json` uses schema `dcc-model-audit/1` and binds `model_sha256` to the audited model file. `rules` uses the 13 English rule keys (`support`, `clash`, `finish`, `material`, `coplanar`, `duplicate`, `scale`, `direction`, `outside`, `placement`, `orphans`, `shelf_light`, `scope_change`). Each rule provides `applicability`, `scope` (array of full instance IDs), `scope_source`, and `rows`. `scope_source` points (`path`, `sha256`, `pointer`) to the identical ID list in an independent native screening file. Empty scopes require `empty_reason` and a source pointing to `{"count": 0, "tested_count": <total_host_objects>}`. Scopes missing any screened object fail closed.

Each row has `id`, `objects`, `position_mm`, `method`, `source`, and `metric` or `probe`. Every scoped object must appear at least once. `source` binds `path`, `sha256`, and JSON `pointer` to original records carrying `model_sha256`. Optional `source.fields` maps metric keys to pointers.

| Rule | Metric & Pass Threshold |
|---|---|
| `support` / `clash` | `gap_mm <= 2` / `depth_mm <= 3` |
| `finish` / `material` / `duplicate` / `orphans` / `scope_change` | `mismatches` / `missing` / `duplicates` / `orphans` / `unauthorized` (non-negative integers; `0` passes) |
| `coplanar` / `outside` | `overlap_mm2` / `outside_mm` (`0` passes) |
| `scale` | `min_mm <= length_mm <= max_mm` |
| `direction` | `deviation_deg <= limit_deg` |
| `placement` | `gap_mm <= 2` and `penetration_mm <= 3` |
| `shelf_light` | All shelves in `coverage` properly lit (`1` passes) |

Probes evaluate directly on the dump: `box_support`, `box_pair`, `face_overlap`, `mesh_identity`, `material_bindings`, `extent`, `vector`, `rectangular_envelope`, `required_hosts`, `shared_services`, `shelf_receivers`, and `baseline_diff` (see `scripts/selftest.py`). Box probes first verify all six faces strictly bound an axis-aligned solid box. Organic shapes, non-rectangular rooms, dense meshes, and actual UV wood grain require native or narrow-phase intersection evidence. `shelf_receivers` reads per-shelf emitter `enabled`, `emissive`, `host`, `world_endpoints_mm`, `direction_world`, height offset, and interval union coverage.

## Local Edit Evidence Reuse

Formal render gates still scan the full saved model SHA, confirming applicability on all rules via same-revision native screening originals. Local diagnostic runs may request evidence reuse for unaffected objects on `support`, `clash`, `coplanar`, `scale`, or `placement`. Native probes always recompute on the current model.

- Current `audit` binds `change_plan` (`dcc-batch/1`) and `evidence_index: {path, sha256}` using `schema: "dcc-local-evidence-reuse/1"`, pinning current `model_sha256`, `baseline_scene`, and `baseline_audit`. Both current and baseline audits must bind the exact same `approved_basis: {path, sha256}`, host, host version, and units.
- Each reused measurement must match the baseline audit's rule, row ID, objects, `position_mm`, and `metric`, and point to the exact same `source` file and JSON Pointer bound to the baseline `model_sha256`.
- The validator verifies baseline fingerprints and actual changes across targets, old/new bounds, and registered coupling links (`host`, `rest_on`, `companions`, `coupling-rules.json`). Any affected or ambiguous object must be re-measured.

## Wall-Floor-Ceiling Finish Seams

Design schemas, approval statuses, and tolerances follow the `space-model/v0` three-plane setout and seam specification. Both the approved layout JSON and the native host sidecar retain originals and SHA-256 hashes.

- `audit.json` declares `finish_seams` with `layout: {path, sha256}` pointing to `space-model.json` (`schema: "space-model/v0"`), matching `approved_revision` and `finish_layout.frame_id`. `required: true` marks mandatory verification; optional `zone_refs: [{uid, sub_id}]` scopes zones.
- `scene-dump.json` declares `finish_seam_evidence: {path, sha256}` pointing to the native sidecar (`schema: "dcc-finish-seams-native/1"`). Declaring either side triggers seam verification. SketchUp per-face UV fingerprinting uses `su-face-evidence/2`: validate `|q| > 1e-12`, normalize `(u/q, v/q)`, quantize normalized UVs (`1e-7`) and sample coordinates (`1e-5 mm`), canonicalize `-0.0` to `0.0`, and hash.
- In cold-reopened SketchUp models, locate native records from `host_ref` instances via `finish_layout` attributes (`seam_uid`, `seam_sub_id`, `member_id`, `edge_role`: `lip_a`, `lip_b`, `bottom_a`, `bottom_b`), reading actual edge endpoints, adjacent faces, groove walls, and groove bottoms. Accumulate full instance-path transforms and apply `native_to_project`.
- Verify centerline, slope/elevation, groove width/depth, coverage ratio, wall-floor / wall-ceiling fold stations, approved offsets, witness point faces/materials/textures, UV phase/direction/scale, and keepout clearances.

| Native Sidecar Field | Contract |
|---|---|
| Header | `schema: "dcc-finish-seams-native/1"`, `host` (`"su"`, `"max"`, `"blender"`), native `version`, `model_sha256`, `layout_sha256`, `frame_id`, row-major `native_to_project` 4x4 matrix. |
| `rows[]` | `seam_ref: {uid, sub_id}`, `member_id`, `instance_path`, `edges` (`lip_a`, `lip_b`, `bottom_a`, `bottom_b` arrays of `{pid, points_mm, face_pids}`), and `witnesses`. |
| `rows[].witnesses[]` | `id`, `face_pid`, `side` (`front`/`back`), `material_id`, `texture_sha256`, `point_mm`, raw `uvq`, and `mapping` (`positioned`, `default`, `projected`, `explicit`, or `unverified`). |

`scan` and formal `gate` enforce the same rules. Reports populate `checks.finish_seams` with `geometry_status` and `uv_status`. Failures, missing approvals, missing members, stale hashes, or unverified mappings block as P0 with exit code `2`.

### Max and Blender Finish-Seam Integration

Cross-host seam integration shares the same approved layout, coordinates, and thresholds (centerline/station/elevation tolerance `1 mm`, UV phase tolerance `0.02` cycles) across SketchUp (`skp-mesh-v1`), 3ds Max (`jsonl-triangles-v1` evaluated mesh + map channel), and Blender (`jsonl-triangles-v1` evaluated depsgraph polygons, face loops, `edge_ids`, UV layer, and Point Mapping node path).

- Formal `gate` verifies `native_context` matches the job view settings: for Max, `frame_ticks` and `renderer_class`; for Blender, `scene`, `view_layer`, `frame`, `engine`, `subframe == 0`, and `depsgraph_mode == "RENDER"` (or `"VIEWPORT"` with `render_equivalent: true`).

### Aperture and Strip-Light Evidence

- Apertures (`audit.apertures`): locate `opening`, `frame`, `support`, and optional `leaf` in `scene.objects`; verify clear width/height and frame-to-support anchor gaps via witness points lying on native faces, plus full sweep clearances (`hinge`/`slide`) against visible obstacles.
- Strip lights (`shelf_receivers`): verify `enabled`, `emissive`, `host`, `world_endpoints_mm`, `direction_world`, height offset, and per-shelf interval union coverage. Missing hosts or unverified emission/direction block as `UNCHECKED`.

### Active Readback vs. Formal Evidence

Active Blender readbacks locate the user's live session (PID, start time, host version, path/dirty state, Scene, View Layer, frame, depsgraph mode). Formal evidence always comes from a cold-reopened background host reading the saved disk model and verified SHA-256.

## Two-Stage Same-Revision Gate

### Formal Still Jobs

Formal still submissions for SketchUp, 3ds Max, and Blender use an immutable `dcc-render-job/1` manifest binding saved `model`, `scene`, `audit`, and optional `ledger`:

| Field | Requirement |
|---|---|
| `schema`, `host`, `job_id`, `attempt_id` | `schema: "dcc-render-job/1"`, `host` in `{"su", "max", "blender"}`, stable alphanumeric IDs. |
| `model`, `scene`, `audit`, `ledger` | `{path, sha256}` references; `audit.change_plan` pins `dcc-batch/1`. |
| `views[]` | Unique `id`, `adapter`, `camera`, `settings`, `output` (`.png`), `export_receipt` (`.json`), `render_receipt` (`.json`). Standalone adapters require distinct exports per view; direct adapters share the approved native file. |
| SU Camera | Exact SketchUp Scene `name`, `eye`/`target` (world mm), unit `up` vector, boolean `perspective`, `fov` + optional `fov_axis` (`vertical`/`horizontal`) or orthographic `height` (mm). |
| `settings` | Valid `width`, `height`, and adapter-locked engine/native parameters. |
| `views[].dependencies` | Mandatory explicit `{path, sha256}` list (or `[]` when fully packed) for direct host adapters; Standalone adapters validate static export dependencies recursively. |
| `views[].artifacts` | Optional `{master: null, display: null}` placeholders only. |

| Adapter | Submission & Verification Scope |
|---|---|
| `su-standalone` | Default for `host: "su"`. Uses SU native export + V-Ray Standalone (`cpu`, `cuda`, `rtx`, optional `max_time`, `noise`, `cuda_device_mode`). |
| `max-standalone` | `host: "max"`. V-Ray CPU Standalone (`threads`, `preset`, `native`). |
| `max-spa` | `host: "max"`. Direct Max SPA submission (`engine: "vray"`, `native` readback with independent `output_on: false`). |
| `blender-background` | `host: "blender"`. Cold background Blender render locking `scene`, `view_layer`, `frame`, `engine` (`CYCLES`/`BLENDER_EEVEE`), and `native`. |

### Submission Flow

1. Native exporter records `dcc-render-export/1` (`record_export` for standalone `.vrscene`, `prepare_native` for direct adapters) verifying source model SHA, camera readback, settings, and dependencies.
2. `preflight.py gate --stage render --job <job> --view <view_id> --out <approval_dir>` re-scans model rules and writes `render-check.json` and `render-approval.json` (`dcc-render-approval/1`). Refuses existing output/receipt paths or trailing ad-hoc commands.
3. Renderer writes to an isolated staging path, verifies PNG format/dimensions and renderer log readback (`finish`), atomically links the final PNG, and writes `dcc-render-receipt/1`.
4. `preflight.py gate --stage deliver --job <job> --visual <visual.json> --out <delivery_dir>` verifies every job view has a valid render receipt and a full-frame `dcc-visual/1` review referencing the exact delivered PNG.

V-Ray `.vrscene` dependency resolution recursively follows literal `#include` directives and static asset fields, blocking dynamic tokens, ambiguous paths, opaque external archives, and unapproved output path overrides.

### Legacy Compatibility and Independent Visual Review

`gate` without `--job` runs read-only model checks; formal production renders/deliveries for native hosts require `--job`.

`visual.json` uses `schema: "dcc-visual/1"`, `model_sha256`, `reviewer`, `method`, and `views[]` (`camera`, `image`, `objects`, `observation`, `findings`, plus `view_id` on formal jobs). When reviewing lightweight previews, `source_image` links the raw full-frame image and Pillow verifies aspect ratio and downsampled pixel parity (or 1:1 `crop_xywh` parity).

Defects generate deterministic `MC-` IDs. Passing `--previous-check` or `audit.previous_check` tracks prior issues: visual defects cannot be closed by reusing an old image; they move to `FIXED_PENDING_REVIEW` until machine checks pass and a new full visual review confirms `FIXED_VERIFIED`.

## Independent Organization Check

`audit.json` adds an optional `organization` block (mandatory when `--require-organization` is passed or when a `dcc-batch/1` plan performs structural reorganization). `scene-dump.json` provides `organization` using `schema: "dcc-organization-native/1"` with `host`, `nodes` keyed by native ID, `contexts`, and (for SU) `raw_tag_violations`.

- Shared node expectations: `name`, `kind`, `parent`, `ancestor`, `business_id`, `shared_with`, `independent_from`.
- Host-specific expectations: SU (`tag`, `definition`, `unique_group`, `raw_scope_roots`), Max (`layer`, `group_head`, `group_member`, `group_open`), Blender (`collection`, `instance_collection`).
- `visibility` clauses verify `(context, channel, target, visible)` against host-exported contexts (`tags`/`viewport` for SU; `viewport`/`render` for Max and Blender).

## Execution Protocol

1. `impact` takes `--scene`, `--target` (repeatable), optional `--relations`, `--proposed`, `--audit`, `--seam`, and `--out`.
2. `plan` takes `--scene`, `--impact`, `--actions`, optional `--previous`, and `--out`. Actions (`follow`, `reseat`, `remove`, `add`, `keep`) require `id`, `object`, `action`, `reason`, `source`, `expect`, and optional `issues`. Retry budget defaults to 1 attempt for `P2` and 2 for `P0`.
3. SketchUp batch runner `scripts/apply_su_batch.rb` (`DCCPreflightBatchSU.run`) freezes the plan, executes one native transaction (`rest_on`, `translate_mm`, `assign_faces`, `expect.world`, `add`, `remove`), saves a new work copy, and emits `dcc-native-batch/1`.
4. `reconcile` verifies `before_sha256`, `model_sha256`, `batch_sha256`, action receipts, cold-reopened `expect` parity, authorized SU identity moves, and `su-face-evidence/2` sidecar hashes, emitting `dcc-ledger/1`.

## Native API References

- SketchUp: [Face](https://ruby.sketchup.com/Sketchup/Face.html), [InstancePath](https://ruby.sketchup.com/Sketchup/InstancePath.html)
- Blender: [Dependency Graph](https://docs.blender.org/api/current/bpy.types.Depsgraph.html), [Mesh](https://docs.blender.org/api/current/bpy.types.Mesh.html)
- 3ds Max: [Autodesk xView](https://help.autodesk.com/cloudhelp/2024/ENU/3DSMax-Basics/files/GUID-74ABCC3C-73E3-40E4-B8D3-ED802E05E2E7.htm)

## SU Finish Continuity

An optional SketchUp perspective-page diagnostic supplementing `finish_seams`, evaluating axis-aligned rectangular inspection bands (`cover` / `exclude`) across coplanar front-material polygons in `mm`.

Register room boundaries, openings, wainscot/trims, baseboards/casings, sills, cabinet end/top panels, and cove details independently; do not derive `required` from existing modeled geometry. Provide `finish_coverage` (`basis`, `planes_mm`, `required`, `bands` with `id`, `zone`, `axis`, `at`, `u`, `v`, `material`, `kind`, `pages`, optional `edge_precision_mm <= 0.0001`).

Polygons matching plane tolerance and front material are projected to the band plane to compute union coverage, coplanar overlaps, and first gap (`cover`), or intrusion into forbidden regions (`exclude`). Unbacked or unprovided scopes stay `UNCHECKED`. Curved surfaces, non-coplanar reveals, thickness, and waterproofing require native section/detail verification.
