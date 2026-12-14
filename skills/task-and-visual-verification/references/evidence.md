# Task Ledger, Evidence & Rollback

Re-read the original user requirements, active priorities, and latest changes before listing acceptance criteria. Record frozen baselines, forbidden actions, and previously rejected hypotheses.

Bind a Python 3.10+ interpreter to [task_guard.py](../scripts/task_guard.py) and run inside the project working directory:

```powershell
$taskGuard = '<path-to-task-and-visual-verification>/scripts/task_guard.py'
python -B -X utf8 $taskGuard status ./ledger.json
python -B -X utf8 $taskGuard propose ./ledger.json --hypothesis-id H2 --signature "change author only"
python -B -X utf8 $taskGuard verify ./ledger.json ./review.json
```

| Artifact | Required Fields |
| --- | --- |
| Ledger | `operator`, `reviewer`, `review_mode` (default `dual_agent`). Each entry in `requirements[]` has `id`, `source`, `acceptance`. Revisions may set `expects_change: true` and freeze `active_baseline`. Version tracked via `active_run_id`. |
| Resume State | `active_priority`, `next_resume_point`, `pending_rollback_to`, and `banned_hypotheses[]`. Frozen files listed in `protected[]`. Red-lines listed in `forbidden[]` (`id`, `rule`). |
| Receipt | `ledger_sha256` binds the ledger. Set `source_checked: true` after re-reading requirements; list gaps in `unlisted[]`. Each `items[id]` records `result`, `finding`, `run_id`, `claim_tier`, and `evidence[]`. `forbidden_checks[id]` records `violated` and `evidence`. |
| Artifacts | Relative forward-slash `path` and full `sha256`. Rollbacks record `rollback_verified` (`restored_to`, path, hash) matching `active_baseline`. |

Single-agent cold reviews use `review_mode: "single_agent_cold_audit"`, reading raw requirements and evidence in a fresh context and recording `cold_audit_transcript` (`path`, `sha256`, `isolated_context: true`).

Tag raw observations as `OBSERVED-ONLY` and unverified causes as `HYPOTHESIS`. Causal confirmation requires `CONFIRMED-AB` with `paired_ab` (`isolated_variable` and two `runs[]` entries: `control` and `variant`, sharing `series` and verified `locked_inputs_sha256`, with distinct `render_sha256` outputs). Lock acceptance criteria before running comparisons and only promote a candidate when the primary goal improves with all protected regions passing.

## Snapshots & Safe Rollbacks

Create an immutable checkpoint with `snapshot init`, freezing protected keys via `--frozen-keys` and capping variable changes via `--max-vars`:

```powershell
python -B -X utf8 $taskGuard snapshot init ./state ./approved.json --stage layout --frozen-keys camera
python -B -X utf8 $taskGuard snapshot propose ./state ./candidate.json
```

Write `stage`, `checkpoint`, and `diff_signature` into `ledger.json` under `snapshot`, verify independently, and commit or roll back atomically:

```powershell
python -B -X utf8 $taskGuard snapshot commit ./state ./candidate.json --verdict ACCEPT --ledger ./ledger.json --review ./review.json --verify-receipt ./verify-output.json
```

On failure, commit with `--verdict ROLLBACK` to ban the failed diff signature and preserve the accepted baseline.
