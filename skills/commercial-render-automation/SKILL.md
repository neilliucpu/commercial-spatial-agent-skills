---
name: commercial-render-automation
description: Coordinate end-to-end commercial interior rendering pipelines from CAD or native 3D scenes through white-model clay validation, lighting, PBR surfacing, batch rendering, and final QA gates. Route single-discipline requests to dedicated skills while enforcing look-lock baselines, component registry tracking, round limits, and independent post-render visual sign-off.
---

# Commercial Render Automation

## Pipeline Routing

Use this skill to set the starting stage, protected baseline items, and next reviewable milestone for multi-stage projects or full-suite restyling. Route single-discipline tasks directly to their specialist skill:

| Request Scope | Primary Skill |
| --- | --- |
| Full scene from brief/CAD or suite-wide restyling | `commercial-render-automation` (verify active assets & approved scope first) |
| Locked shot, single material slot edit | `commercial-material-surfacing` (preserve camera, lights, and display chain) |
| Camera framing, verticals, or Scene Page update | `commercial-shot-and-reference` (re-check occlusion and reflections after move) |
| Fixtures, HDRI, or light distribution | `commercial-interior-lighting` |
| VFB curves, LUTs, sampling, or batch render | `commercial-render-output-grading` (run full-scene preflight before final delivery) |
| Component geometry or assembly edits | `dcc-modeling-control` (verify sibling instances and mating clearances) |

## Five-Stage Workflow

1. **BRIEF**: Confirm target camera views, focal subjects, reference intent, and protected items from the approved brief, project intake, and detailing specs. Reuse verified assemblies, textures, proxies, and IES profiles whenever available.
2. **CLAY**: Select 2–3 decision-critical views from native Scene Pages. Lock aspect ratio, perspective/two-point tilt, clipping bounds, and vertical edges. When rendering clay/white-model checks, override opaque target surfaces only—preserve glass transmission, mirrors, emitters, and proxy bindings.
3. **LIGHT**: Freeze geometry and cameras; establish daylight/HDRI direction, practical fixture balance, and tonal hierarchy (`commercial-interior-lighting`). Use LightMix or float masters only within valid group bounds; apply structural/placement changes back in the native scene and cold-reopen to verify.
4. **MATERIAL**: Tune active PBR texture scale, roughness/glossiness, and bump/normal relief (`commercial-material-surfacing`). Inspect representative full frames and 1:1 crops to separate shader, reflection, and color-chain issues.
5. **DELIVER**: Enforce full preflight and post-render gates ([Workflow & Delivery Gates](references/workflow-gates.md)) and `commercial-render-output-grading`. Require independent visual verification from an isolated review pass before declaring final sign-off.

## Approved Baselines (`look-lock`) & Component Registry

- **Preserve `look-lock`**: When an approved baseline exists, preserve its camera, geometry, lighting, exposure, and display chain. For localized edits, audit the saved version, units, persistent IDs / instance paths, and shared definitions (`Make Unique` where needed) before modifying assets.
- **Component & dependency tracking (`scripts/scene_registry.mjs`)**:
  - Maintain `scene-registry.json` mapping stable business IDs to native locators, shared definitions, code/config pointers (`JSON Pointer`), and material/asset dependencies.
  - Run read-only audits (`audit`, `find`, `impact`) to trace blast radius before re-rendering:
    ```powershell
    node ./scripts/scene_registry.mjs audit scene-registry.json --source-files --assets
    node ./scripts/scene_registry.mjs find scene-registry.json desk.01.top
    node ./scripts/scene_registry.mjs impact scene-registry.json material.wood
    ```
- **Crash recovery & memory watchdog**:
  - Track multi-step and multi-frame execution via `step_receipt.py` (in `commercial-render-output-grading`).
  - Continuous background memory monitoring (`scripts/render-guard.ps1`) is **off by default**; enable it (`-Mode Preflight` / `-Mode Watch` / `-Mode Check`) only when explicitly requested or approved after repeated out-of-memory crashes. Never block normal renders or resumption because a historical `watch.json` is absent.
