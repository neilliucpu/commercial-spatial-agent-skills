---
name: commercial-cad-plan
description: Orchestrate 2D commercial interior CAD floor plan design, layout optimization from drafts, revisions, and coordinated construction drawing output. Use first when creating or revising commercial floor plans, DWGs, or drawing sets. Delegate read-only audits, room-use detection, option branching, styling, or 3D rendering to their specialist skills.
---

# Commercial CAD Plan Entry Point

Start from the requested deliverable and load only the specialist skill required for the current step. If only one item needs revision, enter directly at that step. Do not generate style boards, search for renders, launch 3ds Max, or re-fit the entire 3D model by default.

## One Step at a Time

| Current Task | Next Step & Exit Condition |
|---|---|
| Audit drawings without editing | [Read-Only Review](../commercial-cad-review/SKILL.md): check against an independent register, produce a ledger, and keep unchecked items explicit |
| New site intake or base-plan change | Project intake (`commercial-project-intake`): verify source, units, revision, frozen elements, and scope |
| New draft received, unclear room names, or use changes | [Draft Room Uses](../commercial-cad-room-use/SKILL.md): inventory preserved functions and pending zones first |
| Reference 3D model exists and its design intent is adopted | [Plan-Model Translation](../commercial-cad-translation/SKILL.md): verify room IDs and local spatial relations, then rebuild within CAD design boundaries. Skip if no model |
| Lay out spaces, place furniture, and resolve columns/beams/windows | [Layout & Clearances](../commercial-cad-layout/SKILL.md): test a representative room and adjacent rooms, keeping feasible options |
| Substantive trade-offs (bay widths, column hiding, seating types) | [Option Branching](../commercial-cad-options/SKILL.md): present recommended, local-standard, model-intent, and custom paths; proceed reversibly with recommended if unselected |
| Measure model components or align feedback screenshots | [Plan-Model Translation](../commercial-cad-translation/SKILL.md): inspect only the affected local zone |
| Floor plan deliverable only (P-sheets) | Output P-sheets with functions, furniture, doors, and key dimensions; verify and stop |
| Full construction drawing set (C-sheets) | Derive C-sheets from the same plan revision, move to construction detailing (`commercial-construction-detailing`) per sheet list, then [Review](../commercial-cad-review/SKILL.md) |

## Execution Order

- A single CAD file may contain both base-building structure and interior draft lines. Only verified property-original CAD defines architectural structure. Unconfirmed extracted shells are marked as trial-only. Do not guess missing beam soffits, openings, or elevations. Read the draft before cleaning: **inherit room uses by default while allowing dimensional optimization**. Follow explicit user use overrides. Keep useful draft layouts. If a draft conflicts with a reliable native 3D model, test the model's entry relations, door-glazing combinations, orientation, and circulation first, while recalculating dimensions in CAD. Explicit user trade-offs take precedence. A single screenshot never proves physical contact or opening width. Proceed normally without a 3D model.
- Assign stable IDs to every room, shared partition, and door. Terminate partitions at column faces and flush to a specified side. Equal bay widths are not required; verify adjacent rooms, glazing, door swings, window clearances, circulation, and dimensions. Alternative schemes that change room use, add furring/cladding, or reduce capacity must state those consequences explicitly rather than silently dropping functions.
- Option continuation depends on user preference and reversible scope. Present all four options first; if unselected, proceed with Option 1 as a reversible trial. Explicit instructions take precedence, and do not repeatedly ask the same question. Default continuation never constitutes sign-off, demolition approval, or release for issue.
- P-sheets and C-sheets must reference a single plan geometry set and revision. When editing one object, recompute only affected sheets. Flag any version mismatch between drawing set and 3D model. Report script execution, drawing evidence, and site-verification scope separately. Use `review` for full-set verification, `resume` to continue an open ledger, and `audit` only to report explicitly listed checks.

## Command Reference

See [Script Usage](references/commands.md) for CLI invocation via `flow.py`. Do not read reference files unless needed for the active step. Pure visual styling belongs in `commercial-design-planning`.

## Shared Dimension Basis for Standard & Commercial Sets

When producing construction drawings or dimensioning to standard depth, build the sheet list and mandatory dimension segments first, then derive views from the same plan revision. Commercial drawings share the same checks for datum alignment, chain closure, openings, clearances, elevations, and connections. Separate drafting deviations from design-condition conflicts, numbering issues beside affected sheets. Independently derive critical spans from primary sources and freeze the manifest before plotting. When orthogonal native dimensions carry stable IDs and PDFs are text-searchable, run [Depth Check](../commercial-cad-review/references/depth.md) while retaining full `review` scope and specialist holds. Legacy drawings lacking pre-registered IDs go through `review`.

For batch plotting or revision bumps, reserve a fresh output directory first with `flow.py new-run <new_output_dir>` (parent directory must exist). Stop immediately on non-zero exit, preserve prior revisions, and restart under a new revision name. Point all `SAVEAS`, `DXFOUT`, PDF outputs, manifests, and logs to the new run directory; never reuse partial outputs. Deliver only after verifying DWG, cold-reopened DXF, and PDF final states and SHA-256 hashes.

## Multi-Discipline Drawing Sets & View Trees

Standard and commercial packages share [View Manifest & Offline Workbench](references/viewplan.md). Register stable object IDs, views, sheets, disciplines, and revisions before output. When inspecting an existing package, verify source hashes, relative assets, and model-space title frames first. Before delivery, run [Set Check](../commercial-cad-review/references/setcheck.md), then run `flow.py viewplan <view_task.json> <new_dir>` to generate the offline view tree and machine-readable recheck queue. Preserve prior review notes when replacing sheets, templates, or identically named casework, and trace impacts by object ID rather than sheet titles or page order.
