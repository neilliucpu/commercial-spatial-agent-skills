#!/usr/bin/env python3
"""Unified anti-amnesia working ledger, snapshot diff, and completion gate (zero third-party deps)."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
from tempfile import NamedTemporaryFile, mkdtemp
import time

HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ACTIVE_REQ_STATUSES = {"active", "open", "in_progress", None, ""}
INACTIVE_REQ_STATUSES = {"paused", "superseded", "deferred"}
CLAIM_TIERS = {"CONFIRMED-AB", "OBSERVED-ONLY", "HYPOTHESIS"}
REVIEW_MODES = {"dual_agent", "single_agent_cold_audit"}

BOILERPLATE_FINDINGS = {
    "ok",
    "pass",
    "passed",
    "done",
    "good",
    "lgtm",
    "fine",
    "yes",
    "true",
    "verified",
    "checked",
    "completed",
    "normal",
    "no problem",
    "no issues",
    "looks good",
    "all good",
}

SILENT_FAILURE_PATTERNS = [
    ("fatal", re.compile(r"\bFATAL\b", re.IGNORECASE)),
    ("unsupported_bump", re.compile(r"Unsupported\s+bump(?:\s+type)?", re.IGNORECASE)),
    ("failed_uploading", re.compile(r"Failed\s+uploading", re.IGNORECASE)),
    ("traceback", re.compile(r"Traceback\s+\(most recent call last\)", re.IGNORECASE)),
    ("assertion_error", re.compile(r"\bAssertionError\b")),
    ("file_not_found", re.compile(r"\bFileNotFoundError\b")),
    ("zero_tests_ran", re.compile(r"\b0\s+tests?\s+ran\b", re.IGNORECASE)),
    ("migration_skipped", re.compile(r"\bskipped\b", re.IGNORECASE)),
    ("nonzero_errors", re.compile(r"\berrors\s*[:=]\s*[1-9]\d*\b", re.IGNORECASE)),
    ("nonzero_exit", re.compile(r"\bexit[_\s-]*code\s*[:=]\s*[1-9]\d*\b", re.IGNORECASE)),
]


def load_json(path: Path) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(doc, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return doc


def norm_ident(value: object) -> str:
    return value.strip().casefold() if isinstance(value, str) else ""


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def safe_resolve(base: Path, rel: object) -> tuple[Path | None, str | None]:
    if not isinstance(rel, str) or not rel.strip():
        return None, f"Invalid artifact path: {rel!r}"
    if "\\" in rel or ":" in rel:
        return None, f"Use relative forward-slash path under root: {rel!r}"
    posix = PurePosixPath(rel)
    if posix.is_absolute() or any(part in {"", ".", ".."} for part in rel.split("/")):
        return None, f"Path escapes task root: {rel!r}"
    resolved = base.joinpath(*posix.parts).resolve()
    base_resolved = base.resolve()
    if not resolved.is_relative_to(base_resolved):
        return None, f"Resolved path escapes root: {rel!r}"
    return resolved, None


def verify_artifact_record(base: Path, record: object, label: str) -> tuple[Path | None, str | None, str | None]:
    if not isinstance(record, dict):
        return None, None, f"{label}: record must be an object"
    resolved, path_err = safe_resolve(base, record.get("path"))
    if path_err:
        return None, None, f"{label}: {path_err}"
    sig = record.get("sha256")
    if not isinstance(sig, str) or not HEX64_RE.fullmatch(sig):
        return resolved, None, f"{label}: missing or invalid sha256 for {record.get('path')}"
    if not resolved.exists() or not resolved.is_file():
        return resolved, None, f"{label}: artifact does not exist: {record.get('path')}"
    actual = sha256_file(resolved)
    if actual != sig.lower():
        return resolved, actual, f"{label}: sha256 mismatch for {record.get('path')} (expected {sig.lower()[:12]}, actual {actual[:12]})"
    return resolved, actual, None


def sig_tokens(text: str) -> set[str]:
    norm = re.sub(r"[^0-9a-zA-Z]+", " ", text.casefold()).strip()
    return set(norm.split())


def match_banned_hypothesis(signature: str, banned_list: list) -> dict | None:
    if not isinstance(signature, str) or not signature.strip() or not isinstance(banned_list, list):
        return None
    norm_cand = re.sub(r"[^0-9a-zA-Z]+", "", signature.casefold())
    cand_tokens = sig_tokens(signature)
    for entry in banned_list:
        if not isinstance(entry, dict):
            continue
        b_sig = str(entry.get("signature", ""))
        if not b_sig.strip():
            continue
        norm_ban = re.sub(r"[^0-9a-zA-Z]+", "", b_sig.casefold())
        if norm_cand == norm_ban:
            return entry
        ban_tokens = sig_tokens(b_sig)
        if cand_tokens and ban_tokens:
            overlap = len(cand_tokens & ban_tokens) / max(1, min(len(cand_tokens), len(ban_tokens)))
            if overlap >= 0.75:
                return entry
    return None


def finding_is_concrete(text: object) -> str | None:
    if not isinstance(text, str):
        return "finding missing"
    raw = text.strip()
    if not raw:
        return "finding is empty"
    stripped = re.sub(r"[\s.!?,;:'\"`()\[\]{}]+", "", raw.casefold())
    if stripped in BOILERPLATE_FINDINGS:
        return f"boilerplate_finding: {raw!r}"
    non_ws = re.sub(r"\s+", "", raw)
    if len(non_ws) < 12:
        return f"finding_too_short: {raw!r}"
    has_marker = bool(
        re.search(r"([0-9]|[/\\:=]|->|\.[a-zA-Z0-9]{1,5}\b|line\s*\d+|pixel|diff|delta|match|unchanged|preserved|reverted)", raw, re.IGNORECASE)
    )
    if not has_marker:
        return f"finding_lacks_concrete_evidence_marker: {raw!r}"
    return None


def causal_issues(claims, verified_hashes):
    if not isinstance(claims, list):
        return ["Claims must be an array"]
    issues = []
    for index, claim in enumerate(claims, 1):
        level = claim.get("level")
        if level not in {"confirmed-ab", "observed-only", "hypothesis"} or finding_is_concrete(claim.get("finding")):
            issues.append(f"Claim {index} lacks an evidence level or an observation")
        if level != "confirmed-ab":
            continue
        runs = claim.get("runs", [])
        if len(runs) != 2 or {row.get("role") for row in runs} != {"control", "variant"}:
            issues.append(f"Claim {index} requires one control and one variant")
            continue
        control, variant = runs
        if not control.get("series") or control["series"] != variant.get("series"):
            issues.append(f"Claim {index} compares different experiment series")
        locked = control.get("locked_inputs_sha256")
        if locked not in verified_hashes or locked != variant.get("locked_inputs_sha256"):
            issues.append(f"Claim {index} needs the same verified frozen-input record for both renders")
        images = {row.get("render_sha256") for row in runs}
        if len(images) != 2 or not images <= verified_hashes or not norm_ident(claim.get("changed_variable")):
            issues.append(f"Claim {index} requires both verified frames and the changed variable")
    return issues


def scan_log_for_silent_failures(path: Path, ack_list: object) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    acks = ack_list if isinstance(ack_list, list) else []
    valid_acks = set()
    for item in acks:
        if (isinstance(item, dict) and isinstance(item.get("pattern"), str)
                and type(item.get("line")) is int and finding_is_concrete(item.get("reason")) is None):
            valid_acks.add((item["line"], item["pattern"].casefold()))
    hits = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for tag, regex in SILENT_FAILURE_PATTERNS:
            if regex.search(line):
                if tag not in {"fatal", "traceback", "assertion_error", "zero_tests_ran", "nonzero_errors", "nonzero_exit"} and (lineno, tag) in valid_acks:
                    continue
                hits.append(f"silent_failure_in_log ({tag} @ line {lineno}): {line.strip()[:120]}")
                break
    return hits


def check_protected_list(base: Path, protected: object) -> list[dict]:
    drifts = []
    if not isinstance(protected, list):
        return [{"path": "<protected>", "issue": "protected must be a list"}]
    for idx, guard in enumerate(protected):
        _, actual, err = verify_artifact_record(base, guard, f"protected[{idx}]")
        if err:
            drifts.append(
                {
                    "path": guard.get("path") if isinstance(guard, dict) else str(guard),
                    "issue": err,
                    "actual_sha256": actual,
                }
            )
    return drifts


def cmd_status(ledger_path: Path) -> tuple[dict, int]:
    ledger = load_json(ledger_path)
    base = ledger_path.parent
    reqs = ledger.get("requirements", [])
    open_reqs = [
        {"id": r.get("id"), "status": r.get("status", "active"), "acceptance": r.get("acceptance")}
        for r in reqs
        if isinstance(r, dict) and r.get("status") in ACTIVE_REQ_STATUSES
    ]
    drifts = check_protected_list(base, ledger.get("protected", []))
    banned = ledger.get("banned_hypotheses", [])
    payload = {
        "status": "drift-detected" if drifts else "ok",
        "task": ledger.get("task"),
        "review_mode": ledger.get("review_mode", "dual_agent"),
        "active_priority": ledger.get("active_priority"),
        "active_run_id": ledger.get("active_run_id"),
        "active_baseline": ledger.get("active_baseline"),
        "pending_rollback_to": ledger.get("pending_rollback_to"),
        "open_requirements": open_reqs,
        "forbidden_redlines": [f"{f.get('id')}: {f.get('rule')}" for f in ledger.get("forbidden", []) if isinstance(f, dict)],
        "banned_hypotheses": [f"{b.get('id')}: {b.get('signature')}" for b in banned if isinstance(b, dict)],
        "protected_drift": drifts,
        "next_resume_point": ledger.get("next_resume_point"),
    }
    return payload, 1 if drifts else 0


def cmd_propose(ledger_path: Path, hypothesis_id: str, signature: str, override_reason: str | None,
                new_evidence: Path | None = None) -> tuple[dict, int]:
    ledger = load_json(ledger_path)
    pending_rb = ledger.get("pending_rollback_to")
    matched = match_banned_hypothesis(signature, ledger.get("banned_hypotheses", []))
    signature_now = sha256_file(new_evidence) if new_evidence else None
    has_override = (signature_now and matched and signature_now != matched.get("tested_evidence_sha256")
                    and finding_is_concrete(override_reason) is None)

    if pending_rb:
        return {
            "status": "blocked",
            "reason": "pending_rollback",
            "pending_rollback_to": pending_rb,
            "hypothesis_id": hypothesis_id,
            "signature": signature,
        }, 1

    if matched:
        if has_override:
            return {
                "status": "allowed_with_override",
                "hypothesis_id": hypothesis_id,
                "signature": signature,
                "matched_banned": matched.get("id"),
                "override_reason": override_reason,
                "new_evidence_sha256": signature_now,
            }, 0
        return {
            "status": "blocked",
            "reason": "repeat_dead_end",
            "hypothesis_id": hypothesis_id,
            "signature": signature,
            "matched_banned": matched,
        }, 1

    return {"status": "allowed", "hypothesis_id": hypothesis_id, "signature": signature}, 0


def _flatten_json(obj: object, prefix: str = "") -> dict[str, object]:
    out: dict[str, object] = {}
    if isinstance(obj, dict) and obj:
        for k, v in obj.items():
            if re.fullmatch(r"[A-Za-z0-9_-]+", k):
                key = f"{prefix}.{k}" if prefix else k
            else:
                key = f"{prefix}[{json.dumps(k, ensure_ascii=False)}]"
            out.update(_flatten_json(v, key))
    elif isinstance(obj, list) and obj:
        for i, v in enumerate(obj):
            out.update(_flatten_json(v, f"{prefix}[{i}]"))
    else:
        out[prefix or "$"] = obj
    return out


def write_json_atomic(path, value):
    with NamedTemporaryFile(dir=path.parent, prefix=".stage-", delete=False) as stream:
        pending = Path(stream.name)
        stream.write(json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


@contextmanager
def snapshot_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    lock = root / "writing.lock"
    with lock.open("x", encoding="utf-8") as stream:
        stream.write("A checkpoint command owns this state until it finishes.\n")
    try:
        yield
    finally:
        lock.unlink()


def freeze_files(root, inputs, hashes):
    root = root / "versions"
    root.mkdir(exist_ok=True)
    folder = Path(mkdtemp(prefix="accepted-", dir=root))
    for name, path in inputs.items():
        destination = folder / name
        shutil.copyfile(path, destination)
        if sha256_file(destination) != hashes[name]:
            raise ValueError(f"Candidate changed while writing separate snapshot: {name}")
    return folder.name


def accepted_inputs(root, state):
    version = state["checkpoint"]
    if Path(version).name != version or not version.startswith("accepted-"):
        raise ValueError("Invalid checkpoint name")
    before = {}
    for name, signature in state["accepted_hashes"].items():
        if Path(name).name != name:
            raise ValueError("Invalid snapshot file name")
        path = root / "versions" / version / name
        if sha256_file(path) != signature:
            raise ValueError(f"Accepted checkpoint changed on disk: {name}")
        before[name] = path
    return before


def scope_snapshot(state, before, candidate, max_vars, frozen):
    before_hashes = state["accepted_hashes"]
    after_hashes = {name: sha256_file(path) for name, path in candidate.items()}
    differences, variables, problems = [], set(), []
    for name, path in candidate.items():
        if before_hashes[name] == after_hashes[name]:
            continue
        if path.suffix.lower() != ".json" or before[name].suffix.lower() != ".json":
            differences.append({"file": name, "key": "$", "old_sha256": before_hashes[name], "new_sha256": after_hashes[name]})
            variables.add(f"{name}:$")
            if {name, "$", f"{name}:$"} & frozen:
                problems.append(f"Frozen file modified: {name}")
            continue

        left = _flatten_json(json.loads(before[name].read_text(encoding="utf-8-sig")))
        right = _flatten_json(json.loads(path.read_text(encoding="utf-8-sig")))
        for key in sorted(left.keys() | right.keys()):
            has_old, has_new = key in left, key in right
            old, new = left.get(key), right.get(key)
            if has_old and has_new and type(old) is type(new) and old == new:
                continue
            qualified = f"{name}:{key}"
            differences.append({"file": name, "key": key, "old": old, "new": new,
                                "removed": not has_new, "added": not has_old})
            variables.add(qualified)
            if name in frozen or any(
                val == prefix or val.startswith((prefix + ".", prefix + "["))
                for val in (key, qualified) for prefix in frozen
            ):
                problems.append(f"Frozen key modified: {qualified}")
    if not differences:
        problems.append("Candidate has no effective file change")
    if len(variables) > max_vars:
        problems.append(f"Changed {len(variables)} variables, configured maximum is {max_vars}")
    payload = {"stage": state["stage"], "checkpoint": state["checkpoint"],
               "accepted_hashes": before_hashes, "candidate_hashes": after_hashes}
    signature = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    trial = {"stage": state["stage"], "checkpoint": state["checkpoint"], "differences": differences}
    trial_signature = hashlib.sha256(json.dumps(trial, sort_keys=True).encode("utf-8")).hexdigest()
    return {**payload, "diff_signature": signature, "trial_signature": trial_signature, "n_diffs": len(differences),
            "diffs": differences[:50], "violations": problems}


def cmd_snapshot(args):
    root = args.root.resolve()
    state_file = root / "state.json"
    action = args.snap_action
    with snapshot_lock(root):
        if action == "init":
            if state_file.exists() or not args.files:
                raise ValueError("Start with a new state path and at least one source file")
            paths = [Path(name).resolve(strict=True) for name in args.files]
            inputs = {path.name: path for path in paths}
            if len(inputs) != len(paths):
                raise ValueError("Source basenames must be unique")
            hashes = {name: sha256_file(path) for name, path in inputs.items()}
            version = freeze_files(root, inputs, hashes)
            state = {"stage": args.stage, "files": list(inputs), "accepted_hashes": hashes,
                     "checkpoint": version, "max_vars": args.max_vars,
                     "frozen_keys": [key.strip() for key in args.frozen_keys.split(",") if key.strip()],
                     "rejected_signatures": [], "history": [], "release": None}
            write_json_atomic(state_file, state)
            return {"status": "initialised", **state}, 0

        state = load_json(state_file)
        before = accepted_inputs(root, state)
        if action == "advance":
            release = state.get("release")
            next_stage = (release or {}).get("next_stage")
            if not next_stage or next_stage == state["stage"] or args.next_stage != next_stage:
                raise ValueError("Advance requires the exact next stage in the accepted completion review")
            state["stage"], state["release"] = next_stage, None
            write_json_atomic(state_file, state)
            return {"status": "advanced", "stage": next_stage, "checkpoint": state["checkpoint"]}, 0

        if len(args.files) != len(state["files"]):
            raise ValueError("Candidate files must match the full accepted file list in its recorded order")
        candidate = {name: Path(source).resolve(strict=True) for name, source in zip(state["files"], args.files)}
        if any(path.suffix.lower() != before[name].suffix.lower() for name, path in candidate.items()):
            raise ValueError("Candidate files must use the same format as the accepted inputs")
        frozen = set(state["frozen_keys"]) | {key.strip() for key in args.frozen_keys.split(",") if key.strip()}
        scope = scope_snapshot(state, before, candidate, min(args.max_vars, state["max_vars"]), frozen)
        signature = scope["diff_signature"]
        if scope["trial_signature"] in state["rejected_signatures"]:
            scope["violations"].append(f"Repeat of previously rejected candidate diff ({signature})")
        if action == "propose":
            return {"status": "hold" if scope["violations"] else "allowed", **scope}, int(bool(scope["violations"]))
        if args.diff_signature and args.diff_signature != signature:
            raise ValueError("The supplied proposal signature is for different files")

        if args.verdict == "ROLLBACK":
            if scope["trial_signature"] not in state["rejected_signatures"]:
                state["rejected_signatures"].append(scope["trial_signature"])
        else:
            if scope["violations"]:
                return {"status": "hold", **scope}, 1
            if not args.verify_receipt or not args.ledger or not args.review:
                raise ValueError("ACCEPT requires --ledger, --review and the corresponding --verify-receipt")
            ledger, review = args.ledger.resolve(), args.review.resolve()
            contract = load_json(ledger)
            expected = {"stage": state["stage"], "checkpoint": state["checkpoint"], "diff_signature": signature}
            if contract.get("snapshot") != expected:
                raise ValueError("The reviewed ledger does not name this stage, accepted checkpoint and candidate diff")
            checked, code = cmd_verify(ledger, review)
            if code or load_json(args.verify_receipt) != checked:
                raise ValueError("The acceptance receipt does not match a fresh passing verification on these inputs")
            new_version = freeze_files(root, candidate, scope["candidate_hashes"])
            state["checkpoint"] = new_version
            state["accepted_hashes"] = scope["candidate_hashes"]
            state["release"] = {"next_stage": contract.get("next_stage"),
                                "ledger_sha256": checked["ledger_sha256"], "review_sha256": checked["review_sha256"]}
        state["history"].append({"time": time.strftime("%F %T"), "stage": state["stage"], "verdict": args.verdict,
                                 "candidate": signature, "previous_checkpoint": scope["checkpoint"], "note": args.note})
        write_json_atomic(state_file, state)
        return {"status": args.verdict, "stage": state["stage"], "checkpoint": state["checkpoint"],
                "diff_signature": signature}, 0


def bound_visual(ledger_path, review_path, ledger, review):
    views = ledger.get("visual_views", {})
    receipts = review.get("visual_reviews", {})
    if not isinstance(views, dict) or not isinstance(receipts, dict) or views.keys() != receipts.keys():
        return ["Visual review must cover the exact frozen view list"]
    if not views:
        return []
    from visual_gate import check

    problems = []
    for view, record in views.items():
        plan, plan_sha, issue = verify_artifact_record(ledger_path.parent, record, f"{view}.plan")
        if issue:
            problems.append(issue)
            continue
        artifacts = {}
        for key in ("bundle", "review"):
            path, _, issue = verify_artifact_record(review_path.parent, receipts[view].get(key), f"{view}.{key}")
            if issue:
                problems.append(issue)
            else:
                artifacts[key] = path
        if len(artifacts) != 2:
            continue
        visual = check(artifacts["bundle"], artifacts["review"], expected_plan=plan)
        expected = {"plan_sha256": plan_sha, "view": view, "stage": ledger.get("stage"),
                    "candidate_id": ledger.get("active_run_id"), "accepted_id": ledger.get("accepted_run_id"),
                    "reviewer": ledger.get("reviewer")}
        if {key: visual.get(key) for key in expected} != expected:
            problems.append(f"Visual evidence is for a different plan, stage, version or reviewer: {view}")
        problems.extend(f"{view}: {problem}" for problem in visual["problems"])
        if visual["status"] != "eligible-for-stage-release":
            problems.append(f"View is pending or only eligible for an audit: {view}")
    return problems


def cmd_verify(ledger_path: Path, review_path: Path) -> tuple[dict, int]:
    ledger = load_json(ledger_path)
    review = load_json(review_path)
    ledger_base = ledger_path.parent
    review_base = review_path.parent

    mode = ledger.get("review_mode", "dual_agent")
    if mode not in REVIEW_MODES:
        raise ValueError(f"Unsupported review_mode: {mode!r}")

    operator = norm_ident(ledger.get("operator"))
    reviewer = norm_ident(ledger.get("reviewer"))
    if not operator:
        raise ValueError("Declare ledger operator")
    if mode == "dual_agent" and (not reviewer or operator == reviewer):
        raise ValueError("dual_agent mode requires distinct named operator and reviewer")

    requirements = ledger.get("requirements", [])
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("Declare requirements in ledger before verification")

    req_ids: set[str] = set()
    active_reqs: list[dict] = []
    for row in requirements:
        if not isinstance(row, dict):
            raise ValueError("Each requirement must be an object")
        key = row.get("id")
        if not isinstance(key, str) or not ID_RE.fullmatch(key) or key in req_ids:
            raise ValueError(f"Invalid or duplicate requirement id: {key!r}")
        if not norm_ident(row.get("source")) or not norm_ident(row.get("acceptance")):
            raise ValueError(f"Requirement lacks source or acceptance: {key!r}")
        status = row.get("status", "active")
        if status not in ACTIVE_REQ_STATUSES and status not in INACTIVE_REQ_STATUSES:
            raise ValueError(f"Invalid requirement status for {key!r}: {status!r}")
        req_ids.add(key)
        if status in ACTIVE_REQ_STATUSES:
            active_reqs.append(row)

    problems: list[str] = []
    verified_hashes = set()
    passing_findings = set()
    if not active_reqs:
        problems.append("There are no active requirements eligible for a release")

    if mode == "dual_agent":
        if norm_ident(review.get("reviewer")) != reviewer:
            problems.append("Review is not from the assigned independent reviewer")
    else:
        cold = review.get("cold_audit_transcript")
        if not isinstance(cold, dict) or cold.get("isolated_context") is not True:
            problems.append("single_agent_cold_audit requires cold_audit_transcript with isolated_context=true")
        else:
            cold_path, _, cold_err = verify_artifact_record(review_base, cold, "cold_audit_transcript")
            if cold_err:
                problems.append(cold_err)
            elif cold_path is not None and cold_path.resolve() == ledger_path.resolve():
                problems.append("cold_audit_transcript cannot point to ledger.json")

    expected_ledger_sha = review.get("ledger_sha256")
    actual_ledger_sha = sha256_file(ledger_path)
    if not isinstance(expected_ledger_sha, str) or expected_ledger_sha.lower() != actual_ledger_sha:
        problems.append("ledger_sha256_mismatch: review refers to a different ledger version")

    if review.get("source_checked") is not True or not isinstance(review.get("unlisted"), list):
        problems.append("Independent review missing source_checked=true or unlisted=[] comparison")
    else:
        for missing in review["unlisted"]:
            problems.append(f"Requirement missing from ledger: {missing}")

    forbidden_list = ledger.get("forbidden", [])
    forbidden_checks = review.get("forbidden_checks", {})
    if forbidden_list:
        if not isinstance(forbidden_checks, dict):
            problems.append("forbidden_unchecked: review.forbidden_checks must be an object")
        else:
            for rule_row in forbidden_list:
                fid = rule_row.get("id")
                chk = forbidden_checks.get(fid)
                if not isinstance(chk, dict) or "violated" not in chk:
                    problems.append(f"forbidden_unchecked: missing check for red-line {fid}")
                elif chk.get("violated") is not False:
                    problems.append(f"forbidden_violated: red-line {fid} ({rule_row.get('rule')}) was violated")
                elif finding_is_concrete(chk.get("evidence")) is not None:
                    problems.append(f"forbidden_unchecked: red-line {fid} lacks concrete non-boilerplate evidence")

    pending_rb = ledger.get("pending_rollback_to")
    if pending_rb:
        rb_ver = review.get("rollback_verified")
        if not isinstance(rb_ver, dict) or rb_ver.get("restored_to") != pending_rb:
            problems.append(f"pending_rollback: unresolved rollback to {pending_rb} must be verified before release")
        else:
            baseline = ledger.get("active_baseline") or {}
            _, rb_sig, issue = verify_artifact_record(review_base, rb_ver, "rollback_verified")
            if issue or rb_sig != baseline.get("sha256"):
                problems.append("pending_rollback: restored bytes must match the frozen active baseline")

    attempted_sig = review.get("attempted_hypothesis_signature")
    if isinstance(attempted_sig, str) and attempted_sig.strip():
        matched_ban = match_banned_hypothesis(attempted_sig, ledger.get("banned_hypotheses", []))
        if matched_ban:
            diag = str(review.get("new_diagnostic_condition", "")).strip()
            if len(re.sub(r"\s+", "", diag)) < 8 or diag.casefold() in BOILERPLATE_FINDINGS:
                problems.append(
                    f"repeat_dead_end: attempted signature {attempted_sig!r} matches banned {matched_ban.get('id')} without new_diagnostic_condition"
                )

    items = review.get("items", {})
    if not isinstance(items, dict):
        raise ValueError("review.items must be an object keyed by requirement id")
    for extra in sorted(set(items.keys()) - req_ids):
        problems.append(f"Review item is not in ledger: {extra}")

    active_run_id = norm_ident(ledger.get("active_run_id"))
    hist_runs = [str(r).strip() for r in ledger.get("historical_runs", []) if isinstance(r, str) and r.strip()]
    base_info = ledger.get("active_baseline")
    active_baseline_sha = (
        base_info.get("sha256").lower()
        if isinstance(base_info, dict) and isinstance(base_info.get("sha256"), str) and HEX64_RE.fullmatch(base_info["sha256"])
        else None
    )

    for row in active_reqs:
        key = row["id"]
        actual = items.get(key)
        if not isinstance(actual, dict) or actual.get("result") != "pass":
            problems.append(f"Requirement lacks passing result: {key}")
            continue

        finding_err = finding_is_concrete(actual.get("finding"))
        if finding_err:
            problems.append(f"{key}: {finding_err}")
        elif norm_ident(actual["finding"]) in passing_findings:
            problems.append(f"{key}: Give a separate observation for this requirement")
        else:
            passing_findings.add(norm_ident(actual["finding"]))

        item_run_id = norm_ident(actual.get("run_id"))
        if active_run_id:
            if not item_run_id:
                problems.append(f"{key}: missing run_id (expected {ledger.get('active_run_id')})")
            elif item_run_id != active_run_id:
                problems.append(f"{key}: run_id_mismatch (got {actual.get('run_id')!r}, active {ledger.get('active_run_id')!r})")

        finding_text = str(actual.get("finding", ""))
        mixed_runs = []
        for h_run in hist_runs:
            if norm_ident(h_run) == active_run_id:
                continue
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(h_run)}(?![A-Za-z0-9_])", finding_text, re.IGNORECASE):
                mixed_runs.append(h_run)
        if mixed_runs and actual.get("explicit_baseline_comparison") is not True:
            problems.append(f"{key}: cross_version_mix (mentions historical run(s) {mixed_runs} inside {ledger.get('active_run_id')} without explicit_baseline_comparison=true)")

        tier = actual.get("claim_tier")
        if tier not in CLAIM_TIERS:
            problems.append(f"{key}: invalid or missing claim_tier (expected one of {sorted(CLAIM_TIERS)})")
        elif tier == "HYPOTHESIS":
            problems.append(f"{key}: hypothesis_cannot_pass (claim_tier=HYPOTHESIS cannot close a requirement)")

        ev_list = actual.get("evidence")
        if not isinstance(ev_list, list) or not ev_list:
            problems.append(f"{key}: lacks versioned evidence artifacts")
            continue
        item_hashes = set()
        has_candidate = False
        for idx, ev in enumerate(ev_list):
            ev_path, ev_sha, ev_err = verify_artifact_record(review_base, ev, f"{key}.evidence[{idx}]")
            if ev_err:
                problems.append(ev_err)
                continue
            item_hashes.add(ev_sha)
            has_candidate |= ev.get("role") == "candidate"
            ev_base_sha = ev.get("baseline_sha256")
            if row.get("expects_change") is not False and ev.get("role") == "candidate":
                if ev_sha == active_baseline_sha or ev_sha == norm_ident(ev_base_sha):
                    problems.append(f"{key}: noop_unchanged_candidate ({ev.get('path')} matches the baseline)")

            is_log = (
                ev.get("kind") == "log"
                or ev.get("scan_log") is True
                or (ev_path is not None and ev_path.suffix.lower() in {".log", ".txt"})
            )
            if is_log and ev_path is not None:
                problems.extend(
                    f"{key}: {hit}"
                    for hit in scan_log_for_silent_failures(ev_path, ev.get("acknowledged_warnings"))
                )
        if row.get("expects_change") is True and (not has_candidate or not active_baseline_sha):
            problems.append(f"{key}: revision needs a versioned candidate and a frozen baseline")
        if tier == "CONFIRMED-AB":
            pair = actual.get("paired_ab") or {}
            claim = {"level": "confirmed-ab", "finding": actual.get("finding"),
                     "changed_variable": pair.get("isolated_variable"), "runs": pair.get("runs", [])}
            problems.extend(f"{key}: {issue}" for issue in causal_issues([claim], item_hashes))
        verified_hashes.update(item_hashes)

    for drift in check_protected_list(ledger_base, ledger.get("protected", [])):
        problems.append(f"Protected artifact drift: {drift['issue']}")
    problems.extend(causal_issues(review.get("claims", []), verified_hashes))
    problems.extend(bound_visual(ledger_path, review_path, ledger, review))

    status = "hold" if problems else "eligible-for-release"
    result = {
        "status": status,
        "review_mode": mode,
        "ledger_sha256": actual_ledger_sha,
        "review_sha256": sha256_file(review_path),
        "stage": ledger.get("stage"),
        "active_run_id": ledger.get("active_run_id"),
        "active_requirements": len(active_reqs),
        "total_requirements": len(req_ids),
        "problems": problems,
    }
    return result, 1 if problems else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Reload active task state and verify protected files")
    p_status.add_argument("ledger", type=Path)

    p_propose = sub.add_parser("propose", help="Check proposed hypothesis against banned dead ends & pending rollback")
    p_propose.add_argument("ledger", type=Path)
    p_propose.add_argument("--hypothesis-id", required=True)
    p_propose.add_argument("--signature", required=True)
    p_propose.add_argument("--override-reason", default=None)
    p_propose.add_argument("--new-evidence", type=Path)

    p_verify = sub.add_parser("verify", help="Verify independent completion review against frozen ledger")
    p_verify.add_argument("ledger", type=Path)
    p_verify.add_argument("review", type=Path)

    p_snap = sub.add_parser("snapshot", help="Immutable accepted snapshot & single-variable JSON/file diff")
    p_snap.add_argument("snap_action", choices=["init", "propose", "commit", "advance"])
    p_snap.add_argument("root", type=Path)
    p_snap.add_argument("files", nargs="*")
    p_snap.add_argument("--stage", default="baseline")
    p_snap.add_argument("--next-stage", default=None)
    p_snap.add_argument("--max-vars", type=int, default=1)
    p_snap.add_argument("--frozen-keys", default="")
    p_snap.add_argument("--verdict", choices=["ACCEPT", "ROLLBACK"], default="ROLLBACK")
    p_snap.add_argument("--verify-receipt", type=Path)
    p_snap.add_argument("--ledger", type=Path)
    p_snap.add_argument("--review", type=Path)
    p_snap.add_argument("--diff-signature", default=None)
    p_snap.add_argument("--note", default="")
    return parser


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args()
    try:
        if args.command == "status":
            result, code = cmd_status(args.ledger.resolve())
        elif args.command == "propose":
            result, code = cmd_propose(args.ledger.resolve(), args.hypothesis_id, args.signature,
                                       args.override_reason, args.new_evidence)
        elif args.command == "snapshot":
            result, code = cmd_snapshot(args)
        else:
            result, code = cmd_verify(args.ledger.resolve(), args.review.resolve())
    except (ValueError, TypeError, KeyError, AttributeError, OSError, json.JSONDecodeError) as exc:
        result, code = {"status": "hold", "problems": [str(exc)]}, 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
