# Intake Audit & Resumable Ledger

Use [flow.py](../../commercial-cad-plan/scripts/flow.py). Always start new audits in a fresh directory; never overwrite source drawings.

```powershell
$cad = './skills/commercial-cad-plan/scripts/flow.py'
python -B -X utf8 $cad review '<task.json>' '<audit_dir>'
python -B -X utf8 $cad resume '<audit_dir>'
python -B -X utf8 $cad resume '<audit_dir>' --entries '<batch_evidence.json>'
```

- For a single incoming file, pass the DWG, DXF, or PDF directly as the first argument to emit an inventory and pending scope. DWG inputs run a read-only `AUDIT` (`_N`) and `DXFOUT` via `ACCORECONSOLE` on a temporary copy, saving `native.log` (listed as unverified if no console binary is available). A single file never proves xrefs are complete, registers match, or sheets comply with code. Obtain the brief and native source files promptly while continuing to audit available items.
- Inspect `report.html` filtered by sheet, object, or topic. `summary.json` holds item-level raw results; `next.json` lists the next fillable batch; `pending.json` holds the full queue. Copy pending items to a separate batch file, complete evidence fields, and submit via `--entries`. Complete items with available sources first, document missing sources explicitly, and fix automated failures in a new revision. Exit codes: `3` = unverified/pending items remain, `2` = complete with issues, `0` = all registered items verified without issues, `1` = error. Scripts never issue construction sign-off.
- Manual summary overrides are rejected. Results track `pass`, `issue`, `unverified`, `pending`, and `na` separately. Open a new directory for new revisions and track resolved, carried-over, new, and superseded findings by stable ID.

## Building the Task Manifest

Use UTF-8 JSON. `revision` and `basis` must be non-empty strings. Pin `drawing` (native cold DXF), `contract` (independent check spec), and `register` (independent audit scope) — plus optional files below — using `{"file": "<rel_or_abs_path>", "sha256": "<lower_sha256>"}`. Both `contract` and `register` must share the exact `revision` string. Derive expectations from the project brief, base drawings, sheet list, change log, and selected standards; never copy expectations from the drawing under audit.

- `contract` follows [example.json](example.json). Full-set tasks must list all layouts, bundles, dimensions, and source objects. Each entry in `layouts` records `scales`, `locked`, `visible`, and single-viewport model `center` (audit rotated, clipped, or multi-viewport sheets manually). Set `dimlfac` or `spans` to verify dimension scales; map dimension layers to plotted sheets via `dim_sheets`. `bundle` files reside beside the DXF with hashes, page counts, and paper sizes.
- `register` includes `basis` plus four unique ID arrays: `sheet`, `room`, `door`, and `rcp` (each `rcp` entry must be in `sheet`). `pages` maps PDF filenames to ordered sheet IDs. `expected` specifies independent counts (`sheets`, `rooms`, `doors`, `dimensions`) and `spans` IDs. Without an independent register, only an inventory is possible. Checks expand from [checks.json](checks.json) with dimensions enumerated per entity.
- Extend `extra` for applicable local standards, occupancy rules, and current scope rather than relying solely on built-in checks. Each entry checks one condition with `target` in `('project', 'sheet', 'room', 'door', 'rcp', 'dimension')` and element IDs in `id` (e.g. `{"id":"S04-west","target":"project","group":"Partition-Column","expect":"S04 face flush to column and terminated at column edge","fix":"Verify section and column overlay at both ends","basis":"Approved plan rev & detail ref"}`). Exclude out-of-scope items only with explicit basis.
- Optional `standard` pins a verified local GB/T 50001-2017 PDF (by exact SHA-256) to enable automated checks for Table 3.1.1 / Fig. 3.2.1-1/2 `A2L` left-bound frames (`paper: "A2L"`, `frame_layer`), §5.0.7 `2.5 mm` minimum nominal dimension text height, and §6.0.4/6.0.6 preferred scale ratios. Verify remaining clauses manually from standard pages.
- Optional `intent` pins `intent.json` from `commercial-cad-translation` (`base_sha256` and `plan_sha256` must match `register`) to verify `CADPLAN` XDATA across `CP-*` layers. Optional `motion` pins a `clearance.py` input plus `drawing_sha256` with `motions` and `activity_count` in `register`. Optional `verified` pins an independent geometry verification record with matching `drawing` hash, `base_sha256`, and verifier script hash.

## Submitting Batch Entries

Preserve `id`, `location`, and `run` from `next.json` / `pending.json`. Fill `status` (`pass`, `issue`, `unverified`, `na`), concrete `actual` observation, `basis` clause or project source, `evidence` file path, `sha256`, `locator` (page, handle, and measured item), and `reviewer`. Supply `reason` for any non-`pass` status (including resolving an `unverified` item). One `(sha256, locator)` pair cannot certify multiple items; duplicate IDs in a batch are rejected. Re-verifying a prior `issue` or `unverified` entry requires `recheck: true` and `previous` equal to the `ledger.sig` digest of the prior entry. Start a fresh run directory when source files change.

Always run `resume` on existing directories before referencing results, and resolve any stale-hash or integrity errors first. Denominator recomputation prevents silent omissions and version mixing, but never replaces professional engineering judgment, evidence authenticity checks, or code-applicability determinations.
