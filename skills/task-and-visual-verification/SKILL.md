---
name: task-and-visual-verification
description: Prevent step omissions, manage interruption recovery and priority changes, enforce protected regions, and verify visual reference matching across multi-step workflows and 3D/CAD tasks. Route camera-only tasks to commercial-shot-and-reference, lighting-only tasks to commercial-interior-lighting, and VFB/render submission to commercial-render-output-grading.
---

# Task Completeness & Independent Sign-Off

For reference-matching renders, light-profile verification, and multi-view visual release checks, follow [Visual Reference Verification](references/render-match.md). The same task-ledger and version-control discipline applies to non-3D multi-step workflows.

## 1. Align on Requirements Before Judging Outputs

1. Re-read the user's original goal, latest adjustments, and agreed stage milestones. Enumerate deliverables, acceptance criteria, operator/reviewer roles, protected items, and active priority. Record superseded or paused items with provenance so work can resume cleanly.
2. Express each verifiable user outcome as one discrete ledger item specifying who executes it, which artifact or command output proves it, and what separates pending from passed. Maintain a requirement ledger; independent reviewers should inspect the user's original prompt first, list omissions independently, and reconcile differences before reviewing candidate files.
3. Across stage handoffs, interruptions, or context resets, resume from the last accepted checkpoint and next pending item. Clearly distinguish `submitted`, `received`, `reviewed`, `executed`, and `re-verified`. Save a resume ledger before dispatching revisions, and record any superseded work when a new request preempts an earlier one.

## 2. Sign Off with Verifiable Evidence

1. Report only directly observed outputs, read values, or executed test results. File existence, exit code `0`, tool acceptance, and script summaries each prove only their own layer—inspect actual file contents, protected regions, and normal entry points.
2. In dual-agent workflows, the operator submits candidate artifacts while an independent reviewer verifies versions and writes localized verdicts. In single-agent workflows, run a `single_agent_cold_audit` in an isolated fresh context. Use [task_guard.py](scripts/task_guard.py) with [Ledger & Receipt Format](references/evidence.md) to bind requirement hashes, logs, and artifacts.
3. After any failure, preserve the last accepted baseline. Write down the first observed deviation, primary hypothesis, discriminating evidence, and next action per outcome. Inspect existing receipts or raw outputs first before running minimal A/B comparisons. Each new edit should answer an open question; if two consecutive edits fail to produce distinguishable improvement on the same key discrepancy, switch verification paths or fall back to the best accepted baseline.
4. Validate skill updates against real failures and valid neighboring cases before keeping changes; keep project-specific anecdotes out of core instructions.
