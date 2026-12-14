# Workflow & Delivery Gates

## Pre-Production & Modeling Gates

- **Construction-order alignment**: Verify structural shell (walls, slabs, beams, columns), partition openings, frame/glazing interfaces, and approved finishes before lighting or final prop placement.
- **Invisible fill-light discipline**: Record the active `support_lights` policy (`allowed` by default for commercial visualization, `forbidden` for pure physical daylight checks, `ask` if user confirmation is needed). Remove temporary diagnostic lights from isolation layers prior to production renders.
- **Change coupling & cold-reopen persistence**: Batch full-scene geometry edits in an isolated working copy, save, and cold-reopen to verify native asset persistence before exporting `.vrscene` files. Record SHA-256 checksums of the saved scene, `.vrscene` export, and dependencies before running production preflight (`dcc-model-preflight`: zero `P0` defects and zero unchecked mandatory items).

## Post-Render Independent Verification

1. **Representative preview first**: Render and inspect full-frame previews of representative views to sign off lighting balance, focal subjects, and material response before launching full-resolution batch renders.
2. **Independent final review**: Review final renders using lightweight full-frame previews plus 1:1 inspection crops (`render-review-lightweight`) for glazing edges, fabrics, and dark ceiling corners, bound to exact SHA-256 digests of the saved model, render inputs, and final decoded outputs.
3. **Structured item status**: Grade every required element per view as `PASS`, `FAIL`, or `UNCHECKED` with image region and rationale. Any missing texture, clipped highlight loss where detail is required, obvious color cast, or geometric light leak blocks final visual sign-off until fixed and re-verified under identical camera/exposure/display conditions.

## Iteration Round Limits & Reconciliation

- **Standard cap — 7 rounds**: Default budget when geometry, cameras, and references are locked. Focus round 1 on representative views, ranking top visual gaps and protected items; stop as soon as all designated views pass.
- **Complex cap — 11 rounds**: Permitted only for multi-factor coupling, cross-camera protected-region trade-offs, or incomplete references requiring empirical alternatives. Before entering round 8, document remaining visual gaps, discriminating tests, acceptance criteria, and rollback checkpoints.
- **Anti-spinning rule**: If the same key visual discrepancy shows no measurable improvement across two consecutive rounds, revert to the best verified checkpoint and switch to a controlled isolating test before rendering again.
- **Four-tier evidence separation**: Report file readability, API/host writability, native render exit status, and visual acceptance independently in `render_journal.md`.

## Watchdog & Registry Script Usage

- **Resource guard (`scripts/render-guard.ps1`)**: Only when explicitly authorized for a session, run `-Mode Preflight -StateDir <work_dir>` before launching heavy hosts, or `-Mode Watch` / `-Mode Check` against a confirmed host PID to guard system physical RAM (`MinimumPhysicalGiB`, default 4 GiB), commit headroom (`MinimumCommitGiB`, default 4 GiB), and SketchUp per-process memory thresholds.
- **Registry audit (`scripts/scene_registry.mjs`)**: Validates `schemaVersion: 1` `scene-registry.json` documents, detects parent/dependency cycles, verifies SHA-256 digests on source/config/asset files, and computes affected IDs via `impact`.
