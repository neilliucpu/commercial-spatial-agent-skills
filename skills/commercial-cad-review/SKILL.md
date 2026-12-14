---
name: commercial-cad-review
description: Read-only commercial and standard construction drawing audits across DWG, DXF, and PDF files. Verifies room uses, dimension endpoints, layers, viewports, drawing set registers, missing sheets, and revision regressions. Use directly when auditing without editing; delegate drawing or layout redesign to commercial-cad-plan.
---

# Separate Drawing Review from Drafting

Audit against the local construction drawing standard specified by the user. Confirm the task scope and base-plan revision first, then inspect approved drawings, room lists, revision items, and native cold-reopened exports. Reuse project-specific checkers when available. When performing a read-only audit, never re-lay out rooms, issue sheets, or modify source files.

- Reconcile against the property base plan and source entities. Check layers, nested block geometry, frozen/off states, proxy entities, xrefs, and layouts. A blank layout does not prove model space is empty. Never equate two entities solely by handle when duplicate handles exist.
- Read draft room names and functions first; check for dropped uses, misplaced seating, door swings, column-wall alignment, wall-opening clashes, fixed-glass endpoints, window clearances, and adjacent-room impacts. Build the expected checklist from the brief; if no register exists, emit an inventory only.
- Verify dimensions by true geometric endpoints. Record centerlines, wall faces, column projections, structural openings, and clear openings separately; identical numbers do not mean identical spans. Across multi-sheet sets, inspect master plans, enlargements, door schedules, elevations, reflected ceiling plans, and revision scopes. Check plotted PDF scale bars, text height, missing glyphs, overlaps, and hidden layers.
- Report issue location, basis, expected vs. actual values, and impact. Separate tested items, uncovered scope, site-verification holds, and specialist-discipline holds. Zero errors from a single script never prove readiness for construction.

## Establish Scope Before Summarizing

Even for a single drawing, start a [Ledger Review](references/ledger.md). For an open audit directory, run `flow.py resume <dir>`; start a new directory for a new revision. Derive the denominator independently from the register, rules, and objects. Work through `next.json` in batches with item-by-item evidence, and keep auditing items that already have primary sources. When a systemic defect appears, check all peer objects rather than checking off parent items from a single sample. Append project-specific clauses and conditions to `extra`.

Deliverables are anchored to the freshly recomputed `report.html` and `summary.json`. State the audited revision, scope, and summary first, then group findings by root cause with affected objects and fix order. Separate confirmed issues, conditional trials, pending verification, unchecked scope, and non-applicable items with their basis. Clearly state missing items when an audit is incomplete—never classify pending items as passed. Never treat trial layout parameters as building codes or claim unverified standards are compliant.

## Available Audit Tools

`flow.py audit <cold.dxf> <result.json>` produces a native inventory only. Append `--check <spec.json>` to verify against an independent brief; output lists issues, unchecked scope, and reader warnings. Inspect results on non-zero exit. When inspecting compatible 3D-translated plans, invoke the vertical glazing, fixture footprint, and dimension-chain checker (`check_plan.py`) in [Plan-Model Translation](../commercial-cad-translation/SKILL.md).

See [Check Spec Example](references/example.json) for `--check` input format. `unit` matches DXF `$INSUNITS`; `spans` checks model-space linear/aligned dimensions in input units within `0.02` drawing units and rejects overridden text; `labels` checks model-space text; `objects` checks entity existence; `bundle` checks trusted `cold_sha256`, file hashes, PDF page counts, and paper sizes. These checks verify source consistency and manifest items—they never replace printed scale checks or human review.

## End-to-End Verification from Basis to Plotted PDF

Standard and commercial drawing sets share [Depth Check: Dimensions, Margin Notes & PDF Transfer](references/depth.md). For pre-registered orthogonal native dimensions, run `flow.py depth <task.json> <new_result.json>`. Verify endpoints against base plans or field measurements first, then verify whether CAD geometry, viewports, PDF numbers, and margin notes belong to the same revision. Transfer parity alone does not prove source correctness, and character presence never proves clear passage or code compliance.

When auditing under GB/T 50001-2017, nominal plotted dimension text height must be at least `2.5 mm`. `depth` applies the same floor to direct paper-space text and flags glyph overlaps, out-of-frame glyphs, and long rule-line text intersections. Use `note_slots` and `viewports` in [Depth Check](references/depth.md) for boxed margin notes and multi-scale sheets.

## Full Package & Book Reconciliation

For drawing registers, multi-discipline books, model-space title frames, identically named casework, or cross-sheet callouts, register an independent spec and run `flow.py setcheck` per [Set Check](references/setcheck.md). Reconcile sheet numbers vs. actual geometry, views vs. sheets, and raw geometric sums vs. displayed block sums. Calibrate title-frame block regexes, content layers, and title zones per template. Pass existing sets through [View Manifest](../commercial-cad-plan/references/viewplan.md) to track revision deltas and stale findings.
