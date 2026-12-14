# Commercial Render Reference Matching & Independent Release

## 1. Lock the Visual Baseline

1. Freeze approved geometry, cameras, aspect ratios, and diagnostic display transforms on a working copy. Retain a recoverable baseline render and scene file, and tag each reference image with its exact role (framing, lighting, or material). When an AI reference moves physical objects, sample corresponding surfaces and adjacent members and document the offset.
2. Inspect full-frame reference and representative camera views first. Identify 1-3 visible discrepancies with the largest visual impact, noting what is physically verifiable vs. ambiguous in the reference. Extract 1:1 native crops for key regions and protected zones, documenting light-shape properties (lit surface, onset edge, peak center, coverage, and falloff). Prioritize holistic contrast, structural occlusion, material response, and display chain before micro-tweaks.
3. Read effective native scene bindings, then select the lowest-cost discriminating control: existing AOV channels, local crops, and cross-view reprojection first; full light-group toggles if channels are ambiguous; matched multi-sample baselines when two factors interact. Coordinate multi-round iterations via [workflow gates](../../commercial-render-automation/references/workflow-gates.md).

### Translating Visual Differences into Discriminating Tests

Describe the highest-impact discrepancy as a checkable spatial/optical relationship (figure-ground separation, lit-vs-shadow plane ordering, edge reflections). When silhouettes or occlusions disagree, inspect depth/wireframe/clay views and re-verify source camera alignment before adjusting lighting.

Choose observation angles that distinguish competing hypotheses along the camera ray (direct surface hit vs. transmitted through glass vs. specular reflection). Before running a test render, state which outcome triggers which next action. After each change, return to the full-frame view and verify both overall hierarchy and protected zones.

### Measuring Light Profiles & Highlights

Check active color-mapping settings before interpreting EXR values > 1.0. Measure light falloff on unmapped direct-light or isolated-fixture passes, using geometry/normal/diffuse AOVs and object IDs to confirm exact surface boundaries across shared visible points across cameras.

Protect narrow light coves and local reflections by fixing pixel bands across affected cameras and checking continuity, local peaks, and reflection passes. Verify sample counts and convergence logs before judging parallel test renders; send structural or occlusion edits through [dcc-model-preflight](../../dcc-model-preflight/SKILL.md) first.

For paired surface-luminance sampling across two images, follow [camera and reference measurement](../../commercial-shot-and-reference/references/camera-and-reference.md). For V-Ray Standalone sampling diagnostics, consult [V-Ray SketchUp preflight](../../commercial-render-output-grading/references/vray-sketchup-preflight.md).

## 2. Submit Complete Review Packets

1. Bundle representative full-frame views, 1:1 detail crops, and decision-critical findings per candidate version. Filter technical errors, excessive noise, and evidence gaps locally before independent review.
2. Reviewers evaluate full-frame hierarchy first, then per-region facts before inspecting light parameters and AOVs. Verify across secondary cameras for spill, specular artifacts, or leftover diagnostic lights.
3. On regressions in target or protected areas, roll back to the last accepted checkpoint, log the failed hypothesis, and switch to a testable alternative. Final delivery follows [commercial-render-output-grading](../../commercial-render-output-grading/SKILL.md).

## 3. Local Visual Verification Gate

Run [visual_gate.py](../scripts/visual_gate.py) with Python 3.10+ (requires `pillow` and `numpy`):

```powershell
$visualGate = '<path-to-task-and-visual-verification>/scripts/visual_gate.py'
python -B -X utf8 $visualGate prepare ./plan.json ./packet
python -B -X utf8 $visualGate check ./packet/bundle.json ./review.json
python -B -X utf8 $visualGate native-read ./approved.vrscene --log ./vray.log
```

Declare `stage`, `view`, `goal`, `candidate_id`, `accepted_id`, `operator`, `reviewer`, `reference`, `baseline`, `candidate`, and `native[]` in `plan.json` (`intent` defaults to `revision`; use `read-only-audit` for audits). Normalized `[x0, y0, x1, y1]` region boxes are required per `mode`:

| `mode` | Required `regions` keys |
| --- | --- |
| `light` | `origin`, `shape`, `subject`, `protected` |
| `full` | `subject`, `materials`, `reflections`, `protected` |
| `generic` | `subject`, `protected` |

For V-Ray verification, provide `engine: "vray"`, `native_scene`, `base_scene`, `scene_scope.family` (optionally `scene_scope.clean_lighting: true` and `allowed_plugin_ids`), and render logs in `native[]`. Inspect `#include` and `VRayScene` graphs recursively.

Review full frames and height-aligned side-by-side crops first, submitting pixel `bbox` observations for every region. When `compare_pixels: true` is enabled, explain every flagged delta-E or tile change, and configure `protection_limits` (`max_mean_delta_e`, `reason`) with `comparable_display_and_camera: true` only when camera registration and display transforms match. Register multi-view plans under `visual_views` in the task ledger and receipts under `visual_reviews[view]` per [Ledger & Receipt Format](evidence.md).
