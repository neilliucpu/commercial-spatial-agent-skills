# Single Entry Point — Step-by-Step Commands

Scripts are strictly helpers. When the design intent is confirmed and standard CAD operations suffice, use your CAD tools directly without building unnecessary manifests. Read `--help` first when inspecting a command.

```powershell
$cad = './skills/commercial-cad-plan/scripts/flow.py'
python -X utf8 -B $cad --help
```

Set `CAD_PLAN_DEPS` if vendor dependencies (`ezdxf`, `shapely`, `pypdf`, `pypdfium2`) live outside the active Python environment. Manifests use UTF-8 JSON and outputs must target new file paths or directories. `strip` emits trial layout DXFs; `translate` emits door-glazing alignment overlays; `review` and `resume` generate inspection reports and maintain verification ledgers. For `.dwg` inputs, `review` runs a read-only audit via `ACCORECONSOLE` on a temporary copy. None of these scripts launch 3D DCC tools or send external messages.

| Subcommand | When to Use | How to Handle Output |
|---|---|---|
| `route <task.json>` | Unsure which specialist skill comes next | Prints next skill name from explicit boolean task state |
| `new-run <new_output_dir>` | Reserve a clean revision output folder | Fails if directory exists; parent directory must exist |
| `depth <task.json> <new_result.json>` | Verify CAD-to-PDF dimension & text transfer | Inspect tables and margin flags per [Depth Check](../../commercial-cad-review/references/depth.md) |
| `setcheck <set_task.json> <new_result.json>` | Reconcile sheet register with plotted books | Follow [Set Check](../../commercial-cad-review/references/setcheck.md) |
| `viewplan <view_task.json> <new_dir>` | Inspect revision register, sources, and recheck queue | Open offline workbench per [View Manifest](viewplan.md) |
| `labels <draft.dxf> <labels.json>` | Right after receiving draft, before cleaning | Review model-space text, title blocks, inserts, attributes, and leaders |
| `uses <draft.dxf> <rooms.json> <uses.json>` | Room boundaries exist and uses must be verified | Inherits confirmed uses; leaves unresolved zones unseated |
| `strip <strip.json> <new_dir>` | Partition a continuous horizontal strip | Local trial only; validate adjacencies and circulation separately |
| `clearance <trial.json> <result.json>` | Furniture and route geometry are defined | Reports wall overlaps, boundary violations, sweep/route conflicts per object |
| `options <question.json> <decision.json>` | Substantive spatial trade-off arises | Present 4 options; proceed with recommended if unselected; update via `--prior` |
| `translate <manifest.json> <new_dir>` | Model intent improves on draft or model dimensions are skewed | Read [Translation Card](../../commercial-cad-translation/references/intent.md); outputs design JSON and optional alignment DXF |
| `review <task.json\|DWG\|DXF\|PDF> <new_dir>` | Audit a construction drawing or set | Follow [Ledger Review](../../commercial-cad-review/references/ledger.md); single files produce inventory first |
| `resume <existing_dir> [--entries <batch.json>]` | Continue an open review or submit verified items | Recomputes hashes and status, then read `next.json` |
| `audit <cold.dxf> <inventory.json>` | Native 2D entity inventory | Inventory alone does not grant approval |
| `audit <cold.dxf> <result.json> --check <spec.json>` | Independently check drawn entities against a brief | Checks specified entities, dimensions, layouts, and bundle hashes; never auto-approves |

`route` accepts `goal` in `('intake', 'plan', 'revise', 'sheet', 'review', 'model', 'style', 'replay')` and boolean flags `base_identified`, `draft`, `uses_checked`, `model`, `relations_checked`, `design_choice`, `resolved`, `plan_ready`. Only set a flag to `true` when verified; never use default progression to overwrite approved state.

Example: `{"goal":"revise","base_identified":true,"draft":true,"uses_checked":true,"design_choice":true}` routes to `commercial-cad-options`. Once chosen or defaulted, set `resolved: true` to proceed to layout; when `plan_ready: true`, use `goal: "sheet"` to derive construction sheets.

Boolean conditions accept only JSON `true` or `false` (strings, numbers, or `null` are rejected). Passing `--help` after a subcommand shows its usage. Prefix positional filenames starting with `-` with `./`. Do not mix `review` and `resume` arguments.
