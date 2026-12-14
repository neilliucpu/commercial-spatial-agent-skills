# Depth Check: Dimensions, Margin Notes & PDF Transfer

## 1. Define Required Content Before Drafting

For both standard and commercial projects, compile the required entity list independently from the brief, source drawings, selected option, local standards, and sheet register. Separate base-building structure from interior draft geometry upon intake while preserving base points, units, native handles, and source hashes. When aligning floors or 3D models, verify at least two datum points plus an independent check column or opening; if residuals exceed project tolerance, rebuild locally in CAD and document discarded fields. Perspective views never establish architectural dimensions.

| Sheet Group | Required Locations, Values & Evidence |
|---|---|
| Plans & Enlargements | Per-floor datum and north arrow; overall envelope, room partitions, net rectangles, column faces/projections, wall thicknesses, door openings, nibs, fixed glazing, stops, fixture placement, and dynamic clearances. Closed overall/segment chains traceable back to setting-out datums |
| Doors/Windows & Elevations | Unique tags, quantities, handing, structural opening W/H, frame-outside and finished clear openings, narrowest leaf-open pinch point, mullions, hardware, thresholds, sills, divisions, guarding, and trims. Evaluate egress swing direction, door count, and aggregate clear width separately |
| Flooring & Reflected Ceiling | Zones, setting-out origin, cut-tile margins, threshold level deltas, falls, and substrates. Separate slab/beam soffits, ceiling finishes, lighting axes, bulkheads, cutouts, hangers, access hatches, and MEP clearances. Local model zero must not masquerade as project datum |
| Sections, Details & Casework | Cut lines and view directions, finished faces, thicknesses, returns, shadow gaps, supports, door/operation clearances, countertop cutouts, column junctions, service connections, and access conditions. Closed visible faces still require hidden-substrate checks |

Log each issue beside or beneath the relevant sheet with ID, object, observed value/unit, standard/clause, applicability, target, delta/impact, recommendation, and review status. Separate drafting errors, model-vs-CAD discrepancies, design-condition conflicts, and missing evidence. Never enter zero for missing site measurements; document assumptions for unapproved values. Re-audit affected viewports and schedules whenever dimensions, revisions, or uses change.

## 2. Pre-Registration & Automated Coverage

Build scope from independent CAD setting-out data and the plotting plan. Keep independent recalculations separate from drafting-script exports; matching an export only proves pre-plot-to-PDF transfer. Spot-check high-impact raw endpoints, including identical dimension values located in different rooms. Run on a DXF cold-reopened and saved natively from AutoCAD. The script is read-only and outputs to a new file.

```powershell
python -B -X utf8 ./skills/commercial-cad-plan/scripts/flow.py depth <task.json> <new_result.json>
```

- Requires `ezdxf` and `pypdfium2`. Run separately from `review` and `resume`. Exit `0` means registered checks passed; `2` means issues found; any other non-zero code means unsupported input, missing dependency, or hash mismatch (never release on failure).
- Task JSON pins `revision`, `drawing`, `pdf`, and `scope` (`{"file":"<rel_path>","sha256":"<lower_hex>"}`). `drawing` is the cold DXF, `pdf` is the plotted book, and `scope` is the pre-plot manifest. Lock all three hashes before sign-off.
- `scope` includes matching `revision`, non-empty `basis`, total `dimensions`, `appid`, `min_mm` (minimum plotted text height in mm), `paper_mm` (`[w, h]`), `sheets`, and `spans`. Optional `margins` (`[L, B, R, T]` mm) and `frame_layer` check a single closed 4-vertex polyline frame per sheet.
- `sheets` lists `name`, `title`, `scale` denominator, `dimensions` count, and `required_text` strings in layout/PDF tab order (sheet `name` and `title` are also checked automatically). Pure paper-space table sheets set `scale: 0` and `dimensions: 0`. Single-viewport sheets specify model `center` plus recommended paper `pos` and `size`.
- `spans` lists every orthogonal linear dimension (`{"id":"A01-1","sheet":"A01","layer":"DIM-A01","angle":0,"a":[0,0],"b":[900,0],"mm":900}`). Tag each model-space `DIMENSION` with `appid` XDATA whose first `1000` string equals `id`. Points are in WCS, `angle` is `0` or `90`. Supported only for millimeter units, `dimlfac == 1`, top-down unrotated locked rectangular viewports, and standard center-anchored single-line native `MTEXT` dimension blocks (endpoint tolerance `0.02 mm`, no text overrides or comma decimals).
- Projects each CAD dimension text center onto the PDF page, matches searchable PDF numeric runs 1:1 within `1.35 mm`, and checks character ink boxes for viewport clipping and overlaps. Paper-space notes are compared whitespace-normalized. Always inspect printed linework, masking, margins, and layout visually; retain unchecked items as pending.

## 3. Counter-Examples & Recovery

Validate test runs on memory copies using same-length shifted dimensions, overridden text, frozen dimension layers, clipped viewports, undersized text, omitted paper-space lines, and missing manifest entries. When failures occur, trace back by `id` to raw endpoints and layouts, fix source geometry, dimension styles, or viewports, then cold-reopen, re-plot, and rerun. Never edit PDF text directly or copy expected values from the drawing under audit. Legacy DWGs without XDATA, raster PDFs, unbound multi-viewports, or non-orthogonal dimensions must use the standard `review` workflow.

## 4. Registers & Pure Table Sheets

`audit.py` / `review` allows pure table sheets via `contract.layouts`: `{"paper_only":true,"paper_mm":[594,420],"scales":[],"paper_text":["Room Schedule","Opening Width"]}`. Provide the sheet title and at least two distinct header/key strings independently; omit `center`, `locked`, and model layers. Missing headers or unexpected model viewports fail the check. Never mark a scaled drawing sheet as `paper_only` to bypass viewport checks.

## 5. Second-Pass Checks & Drafting Interface

Under GB/T 50001-2017 §5.0.7, `min_mm` must be at least `2.5` mm (document separate basis outside this scope). The checker verifies nominal height on direct layout text (not inline MTEXT formatting codes); fonts, headers, and CJK/Latin typography still require manual verification under Chapter 5. Empty `required_text` requires a non-empty `note_na` explanation per sheet. Optional extensions:

- **`note_slots` (Fixed Note Rows)**: On `scope` or individual sheets, list `[x, y, h, w]` per `required_text` entry (upper-left `MTEXT` insertion point `(x, y)`, nominal height `h`, width `w` in paper mm). Builds non-overlapping verification boxes `[x-3, y-h-2.4, x+w, y+1.5]` and matches CAD and PDF row text exactly after whitespace normalization. Check `slot_pages` and `checked_rows` in the report.
- **`dim_graphics: "ticks"`**: Verifies each dimension block contains one unbroken dimension line, two extension lines, and two `_OBLIQUE` block inserts within viewport bounds. PDF numeric splitting separates adjacent vertical digit runs only when perpendicular gap exceeds baseline thresholds; verify ambiguous runs on full-scale plots.
- **Multi-Scale Sheets (`viewports`)**: Replace sheet-level `scale`, `center`, `size`, `pos` with a `viewports` list (e.g. `[{"id":"left","scale":20,"center":[2047,1340],"pos":[166,223],"size":[264,262]}, ...]`) and add `"viewport": "<id>"` on each `span`. Viewports must be locked, rectangular, orthographic, and non-overlapping. Optional `frozen_layers` verifies per-viewport layer overrides.
- **PDF Collision Scan**: Flags character ink overlaps, out-of-frame glyphs, and long horizontal/vertical paper-space rules intersecting text. Requires manual visual review; does not verify full linework plotting, multiline wrapping semantics, outlined text, rotated text, or non-rectangular viewports.
- **Revision Isolation**: Always reserve a new directory via `flow.py new-run <new_dir>` first. Prior revisions and source files remain read-only; never mix new DXFs with legacy DWGs or PDFs in one package.
