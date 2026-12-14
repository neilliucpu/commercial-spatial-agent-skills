---
name: commercial-cad-layout
description: Test 2D commercial floor plan zoning, column-wall alignment, daylight room partitioning, furniture ergonomics, and operational circulation. Use directly when asked how to lay out a commercial space; delegate full CAD sheet production to commercial-cad-plan and visual styling to commercial-design-planning.
---

# Validate Commercial Floor Plans Through Operational Motion

Start from user requirements and confirmed draft room functions. Read only the relevant row of [Occupancy Action Cards](references/use-cases.md) when needed. Reference photos convey intent only and never automatically become project constraints.

1. **Lock immovable elements first**. Property-original CAD controls the building envelope, beams, columns, windows, structural openings, shafts, and MEP interfaces. Fix entrances, primary circulation, storefront/frontage, and key room adjacencies first. Where beam soffits or equipment sizes are missing, flag those heights or actions as pending verification while continuing horizontal layout comparisons.
2. **Lay out one representative room and two adjacent rooms**. Test feasible schemes—such as the original draft or bay widths adjusted to column faces. Filter out structural clashes, blocked doors/windows, and dropped functions first. Compare surviving schemes on operational efficiency, daylighting, usable clearance, visual alignment, and modification cost. Adjust bay widths freely within fixed constraints without forcing uniform bays or copying sample dimensions.
3. **Control wall faces**. Specify which face is the finished reference face and which direction wall thickness grows. Prefer aligning finished wall faces flush to column faces and terminating partitions at column edges, letting large columns project into one side rather than hiding everything behind thick furring. Propose cladding/furring only for explicit chase, display, or acoustic needs and report the net area loss. Check trim clearances where casework meets column corners. Preserve confirmed auxiliary uses such as storage; if proposing a use change, present it as an explicit option without renaming rooms prematurely.
4. **Verify contiguous bays**. Sum total room widths, individual bay widths, partition thicknesses, and residual tolerances. Moving a shared wall must update both adjacent rooms, openings, frames, fixed glazing, furniture, and dimensions together. Inspect continuous corridor lines, window mullions, door swing arcs, crossing traffic, and grouped equipment. Fitting a chair statically never proves a person can sit down or pull out.
5. **Present trade-offs when needed** via [Option Branching](../commercial-cad-options/SKILL.md). When a method is already chosen or only annotations change, complete the edit and verify. Never revise an enlargement without updating the master plan.

## Optional Geometry Scripts

- For continuous orthogonal strip partitioning along a known open-fronted back wall, run `flow.py strip <strip_params.json> <new_dir>`. For complex geometries, draft directly in CAD or custom scripts rather than forcing a strip template.
- `flow.py clearance <trial.json> <result.json>` inspects millimeter 2D plans. Define one boundary per zone containing fixed obstacles, furniture shapes, linear `move` displacements, precomputed `sweep` polygons, and explicit `routes`. Inputs accept `[xmin, ymin, xmax, ymax]` boxes or polygon vertex lists. See [Activity Example](references/activity.json) for checking cabinet-door swing vs. restocking route clearance. Exits non-zero when conflicts or unresolved motions exist while still writing the report.

`move` applies a relative `[dx, dy]` displacement and checks its conservative convex hull; use `sweep` for rotational or compound motion and `motion_unknown: true` when parameters are missing. Fixed-to-fixed overlaps are ignored. Named routes test only the drawn strip width and never prove site-wide accessibility, code compliance, or 3D clearance. Run mutually exclusive operating shifts separately.
