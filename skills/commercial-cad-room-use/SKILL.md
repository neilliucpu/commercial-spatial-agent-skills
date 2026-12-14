---
name: commercial-cad-room-use
description: Extract room labels, block attributes, text, and functional adjacencies from commercial 2D CAD drafts into a structured retention inventory to prevent dropped or misidentified rooms. Use only on initial intake, draft revisions, or disputed room uses; commercial-cad-plan orchestrates the full drawing workflow.
---

# Confirm Room Uses Before Placing Furniture

Client floor plan drafts are usually built on top of the property base plan. Inherit existing room functions, preserved adjacencies, and operational goals; partition locations, door swings, and furniture placement remain optimizable design geometry. Property-original structural CAD controls building dimensions, while 3D models only supply design clues. Never override an explicit draft room label based on neighboring rooms, missing furniture, or a 3D model.

1. Extract text, attributes, block names, layers, leaders, room boundaries, and door adjacencies from an unstripped copy of the draft. Identify floors, title-block scopes, before/after plans, and drawing units first. Never merge multiple scheme options in model space into one plan.
2. Locate rooms within the draft's native coordinate system using text insertion points, tagged entities, closed polygons, and leaders. Distinguish known room IDs by floor and room number. Flag boundary points, duplicate names, conflicts, out-of-bounds leaders, and raster underlays for manual verification. Identify rooms on the draft first, then map them to the property base plan via doors, columns/windows, and adjacencies—never re-query original room names against resized room boundaries.
3. Log each room's use and provenance. Explicit user overrides take precedence, and explicit draft room labels take precedence over 3D model appearance. Separate equipment notes, area tags, and title-block metadata. For an empty bay next to workstations, check for storage, janitorial, MEP, or display evidence first; leave unresolved spaces unconfirmed and proceed with other zones.
4. Output the retention inventory, pending zones, and adjacent room IDs. Mark any proposed use change as an optional branch and preserve the original function until explicitly approved. Hand off geometry and placement to [Layout & Clearances](../commercial-cad-layout/SKILL.md).

## Direct Invocation

Run `flow.py labels <raw_draft.dxf> <labels.json>` first to extract unfiltered text. For dense or multi-room drafts, run `flow.py uses <raw_draft.dxf> <rooms.json> <uses.json>` (subsequent runs may pass `<labels.json>` instead of the DXF). Coordinates remain in native draft units without global scaling. Re-extract whenever the draft hash or room boundaries change.

```json
{
  "rooms": [
    {"id": "L1-R1", "box": [0, 0, 3400, 2500], "model_hint": "Legacy model omits desks"},
    {"id": "L1-R2", "polygon": [[3400, 0], [7200, 0], [7200, 2500], [3400, 2500]], "draft_use": "Meeting Room", "draft_record": "Markup A2"}
  ],
  "aliases": {"supply_closet": "storage"}
}
```

Room entries accept optional `user_use` + `user_record`, `draft_use` + `draft_record`, and `draft_sha256` (write `user_use` only for explicit user changes). Inspect `notes` for unrecognized strings and `unassigned` for unmatched labels. The script supports standard room names and user aliases, but cannot guarantee recognition of exploded outline text, xrefs, proxy entities, or multileaders; it never invents uses, moves columns, or writes CAD files.
