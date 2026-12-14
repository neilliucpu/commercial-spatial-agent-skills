---
name: dcc-session-watchdog
description: Verify Windows DCC host process ownership on demand for SketchUp, V-Ray, 3ds Max, Blender, and D5. Use when launching or replacing hosts/standalone renderers, diagnosing crashes or multi-instance conflicts, and safely cleaning up agent-launched processes. Skip when reusing confirmed hosts for routine reads/saves; resident memory monitoring is off by default.
---

# DCC Session Watchdog & Ownership Ledger

## When to Use

- Skip for routine reads, edits, saves, and native queries on an already confirmed host session.
- Use on demand when diagnosing crashes, hangs, or multi-instance conflicts, or when verifying whether a previous process exited (checking PID, creation ticks, executable path, and model binding). See [Windows Process Ownership](references/process-ownership.md) for registry details.
- Use the ledger workflow below whenever launching or replacing a host or standalone renderer so agent-spawned process trees can be tracked and cleaned up safely without closing user windows.

## Controlled Session Ledger (Windows Python 3.11+)

Run [session_ledger.py](scripts/session_ledger.py) from the task working directory (default ledger path: `work/dcc-session-ledger.json`, or specify `--ledger <path>`):

```powershell
$sessionLedger = '<path-to-dcc-session-watchdog>/scripts/session_ledger.py'
python -B -X utf8 $sessionLedger --help
```

1. **Initialize (`begin`)**: Before launching a host or worker, run `begin --mode formal --model <abs-working-copy-path>` (or `readonly` / `temp`). Pass `--controller-pid <pid>` if an orchestrator supervises the session. `begin` reconciles prior closed/orphaned ledgers on the same machine while preserving active user or other-task sessions.
2. **Launch (`start`)**: Write the executable path and arguments as a JSON string array and run `start --argv <args.json>`. The process starts suspended, records PID, creation ticks, and executable path, and binds to a Windows Job Object before resuming. Use `inspect` to check child processes.
3. **Import or Bridge (`import-guard` / `bridge`)**: If an instance was started via [instance-guard.ps1](scripts/instance-guard.ps1), import it using `import-guard --proof <launch.json> --guard-baseline <baseline.json>`. Record user-window saves with `bridge --model <saved-path>`.
4. **Formal Readback (`readback`)**: After saving a formal model and verifying it independently, pass `{ "ok": true, "readback": true, "model": "<abs-path>", "sha256": "<hash>" }` to `readback --proof <receipt.json>`.
5. **Cleanup (`finish` / `recover`)**: Wait for active renders to finish (or stop cleanly via the renderer), then run `finish` (`--wait 5`..`10`). The script posts clean window close messages first and only terminates identity-verified owned processes that remain after the grace period, skipping services, protected user windows, and active render workers.

## Ownership Rules

- Maintain one fixed `-StateDir` (such as `work/instances`) per task together with the shared machine registry (`%LOCALAPPDATA%/Codex/render-instance-guard`).
- Preexisting user or other-task processes are listed separately and never claimed by title, filename, or PID number alone; Windows process handles verify `(pid, start_ticks, executable_path)`.
- Default cap is 1 host per DCC family per task unless parallel instances are explicitly planned via `-Limit`.
- Resident memory watching is permanently **off by default** and only started for a single authorized session after explicit user approval or repeated crashes.
