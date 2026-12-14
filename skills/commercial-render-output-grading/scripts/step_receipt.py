"""Record verified work steps and frame sequence continuity in a project-local ledger."""

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
from contextlib import closing
from pathlib import Path


def artifact_receipt(filename):
    path = Path(filename).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not before.st_size:
            raise ValueError(f"Expected a nonempty regular file: {path}")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        after = os.fstat(stream.fileno())
    current = path.stat()
    if not os.path.samestat(before, current) or any(
        (s.st_size, s.st_mtime_ns) != (before.st_size, before.st_mtime_ns)
        for s in (after, current)
    ):
        raise ValueError(f"File changed while being checked: {path}")
    return {"path": str(path), "bytes": before.st_size, "sha256": digest.hexdigest()}


INPUT_SCHEMA = "dcc-step-inputs/1"
SHA256 = re.compile(r"[a-f0-9]{64}")


def json_key(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def unique_json_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate recovery input manifest key: {key!r}")
        result[key] = value
    return result


def input_binding(filename, *, check_files=True):
    if filename is None:
        return None
    filename = filename.resolve(strict=True)
    doc = json.loads(filename.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_json_fields)
    if not isinstance(doc, dict) or set(doc) != {"schema", "inputs", "context"} or doc["schema"] != INPUT_SCHEMA:
        raise ValueError("Unknown recovery input binding schema.")
    inputs, context = doc["inputs"], doc["context"]
    if (not isinstance(inputs, dict) or "model" not in inputs or not isinstance(context, dict)
            or not isinstance(context.get("revision"), str) or not context["revision"].strip()):
        raise ValueError("Recovery binding requires the complete named inputs and a revision.")
    current = {}
    for role, reference in inputs.items():
        if (not role.strip() or not isinstance(reference, dict) or set(reference) != {"path", "sha256"}
                or not isinstance(reference["path"], str) or not reference["path"].strip()
                or not isinstance(reference["sha256"], str) or not SHA256.fullmatch(reference["sha256"])):
            raise ValueError(f"Invalid recovery input reference: {role!r}")
        source = (filename.parent / reference["path"]).resolve()
        if check_files and artifact_receipt(source)["sha256"] != reference["sha256"]:
            raise ValueError(f"Recovery input digest changed: {role} ({source})")
        current[role] = {"path": str(source), "sha256": reference["sha256"]}
    if "sequence" in context:
        context = dict(context, sequence=sequence_settings(context["sequence"], filename.parent))
    return {"schema": INPUT_SCHEMA, "inputs": current, "context": context}


def sequence_settings(value, root):
    integers = ("digits", "start", "end", "step", "fps", "width", "height")
    required = {*integers, "fps_base", "directory", "prefix"}
    if (not isinstance(value, dict) or not required <= value.keys()
            or any(type(value[key]) is not int for key in integers)
            or value["start"] > value["end"] or any(value[key] <= 0 for key in integers if key not in ("start", "end"))
            or not isinstance(value["directory"], str) or not value["directory"].strip()
            or not isinstance(value["prefix"], str)
            or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in value["prefix"])
            or value.get("format", "PNG") != "PNG"
            or type(value["fps_base"]) not in (int, float)
            or not math.isfinite(value["fps_base"]) or value["fps_base"] <= 0):
        raise ValueError("Invalid expected PNG sequence settings or frame range.")
    directory = (root / value["directory"]).resolve()
    if directory.exists() and not directory.is_dir():
        raise ValueError("The bound frame output directory is not a directory.")
    return dict(value, directory=str(directory))


def binding_matches(previous, binding):
    saved = previous["input_manifest"] if "input_manifest" in previous.keys() else None
    current = json_key(binding) if binding is not None else None
    if saved != current:
        raise ValueError("The current complete input binding differs from the original attempt.")


def binding_sha(binding):
    return hashlib.sha256(json_key(binding).encode("utf8")).hexdigest()


def bound_sequence(binding):
    if binding is None or "sequence" not in binding["context"]:
        raise ValueError("Frame verification requires a bound native sequence.")
    return binding["context"]["sequence"]


def expected_frames(spec):
    return range(spec["start"], spec["end"] + 1, spec["step"])


def frame_path(spec, frame):
    directory = Path(spec["directory"])
    path = directory / f'{spec["prefix"]}{frame:0{spec["digits"]}d}.png'
    if path.resolve() != path:
        raise ValueError(f"Frame aliases an output outside its approved path: {path}")
    return path


def preexisting_sequence_files(spec):
    directory = Path(spec["directory"])
    if not directory.exists():
        return []
    named = re.compile(re.escape(spec["prefix"]) + r"-?\d+\.png", re.IGNORECASE)
    return [path for path in directory.iterdir() if named.fullmatch(path.name)]


def check_frame(path, spec):
    from PIL import Image

    receipt = artifact_receipt(path)
    with Image.open(path) as picture:
        if picture.format != "PNG" or picture.size != (spec["width"], spec["height"]) or picture.n_frames != 1:
            raise ValueError(f"Expected a single correctly sized PNG frame: {path}")
        picture.load()
    if artifact_receipt(path) != receipt:
        raise ValueError(f"Frame changed while decoding: {path}")
    return receipt


def record_frame(db, args, previous, binding):
    if previous is None or previous["status"] != "running":
        raise ValueError("Record a frame only for a registered running attempt.")
    binding_matches(previous, binding)
    spec = bound_sequence(binding)
    if args.frame not in expected_frames(spec):
        raise ValueError("Frame does not belong to the approved range and step.")
    expected = frame_path(spec, args.frame)
    actual = args.artifact.resolve(strict=True)
    if actual != expected:
        raise ValueError("The native frame path differs from the bound output path.")
    receipt = check_frame(actual, spec)
    row = db.execute("SELECT artifact FROM frames WHERE step=? AND attempt=? AND frame=?",
                     (args.step, args.attempt, args.frame)).fetchone()
    encoded = json_key(receipt)
    if row and row["artifact"] != encoded:
        raise ValueError("The frame already has a different immutable receipt.")
    if row is None:
        db.execute("INSERT INTO frames (step, attempt, frame, artifact) VALUES (?, ?, ?, ?)",
                   (args.step, args.attempt, args.frame, encoded))
    return {"frame": args.frame, "binding_sha256": binding_sha(binding), "artifact": receipt}


def sequence_state(db, args, previous, binding):
    if previous is None:
        raise ValueError("No such sequence attempt. Record begin before rendering.")
    binding_matches(previous, binding)
    spec = bound_sequence(binding)
    rows = db.execute("SELECT frame, artifact FROM frames WHERE step=? AND attempt=? ORDER BY frame",
                      (args.step, args.attempt))
    records = {row["frame"]: json.loads(row["artifact"]) for row in rows}
    expected = {frame: frame_path(spec, frame) for frame in expected_frames(spec)}
    conflicts, verified, pending = [], [], []
    for escaped in sorted(set(records) - expected.keys()):
        conflicts.append({"frame": escaped, "reason": "Frame receipt lies outside the approved range."})
    for frame, path in expected.items():
        if frame in records:
            old = records[frame]
            try:
                current = artifact_receipt(path)
                if old != current:
                    raise ValueError("File bytes or path differ from the verified frame receipt.")
            except (OSError, ValueError) as error:
                conflicts.append({"frame": frame, "path": str(path), "reason": str(error)})
            else:
                verified.append(frame)
        elif path.exists():
            conflicts.append({"frame": frame, "path": str(path), "reason": "Unregistered output exists."})
        else:
            pending.append(frame)
    expected_paths = set(expected.values())
    for path in sorted(preexisting_sequence_files(spec)):
        if path not in expected_paths:
            conflicts.append({"path": str(path), "reason": "Extra frame filename in the sequence output."})
    complete = not conflicts and not pending and previous["status"] != "failed"
    result = {"step": args.step, "attempt": args.attempt, "status": previous["status"],
              "binding_sha256": binding_sha(binding), "verified": verified, "pending": pending,
              "conflicts": conflicts, "resumable": previous["status"] == "running" and not conflicts,
              "complete": complete}
    return result, [records[frame] for frame in verified]


def begin(db, args, previous, binding):
    if previous:
        binding_matches(previous, binding)
        if previous["begin_reason"] != args.reason:
            raise ValueError("This attempt ID already has a different starting reason.")
        return False
    latest = db.execute(
        "SELECT attempt, status FROM attempts WHERE step=? ORDER BY rowid DESC LIMIT 1",
        (args.step,),
    ).fetchone()
    if latest and latest["status"] != "failed":
        raise ValueError(f"Step already has attempt {latest['attempt']!r} ({latest['status']}).")
    if binding is not None and "sequence" in binding["context"]:
        spec = bound_sequence(binding)
        directory = Path(spec["directory"])
        for row in db.execute("SELECT input_manifest FROM attempts WHERE input_manifest IS NOT NULL"):
            prior = json.loads(row["input_manifest"])["context"].get("sequence")
            if prior is not None and Path(prior["directory"]) == directory:
                raise ValueError("The bound sequence output directory already belongs to another attempt.")
        if preexisting_sequence_files(spec):
            raise ValueError("Start the sequence in a fresh directory without other frame outputs.")
    db.execute(
        "INSERT INTO attempts (step, attempt, status, begin_reason, input_manifest) VALUES (?, ?, 'running', ?, ?)",
        (args.step, args.attempt, args.reason, json_key(binding) if binding is not None else None),
    )
    return True


def complete(db, args, previous, receipts):
    if not previous:
        raise ValueError("No such attempt. Record begin before running the operation.")
    status = "verified" if args.action == "finish" else "failed"
    reason = args.reason if status == "failed" else ""
    evidence = json.dumps(receipts, ensure_ascii=False)
    if previous["status"] != "running":
        if (previous["status"], previous["end_reason"], previous["artifacts"]) == (status, reason, evidence):
            return
        raise ValueError("This attempt already ended with a different result.")
    db.execute(
        "UPDATE attempts SET status=?, end_reason=?, artifacts=?, ended_utc=CURRENT_TIMESTAMP "
        "WHERE step=? AND attempt=?",
        (status, reason, evidence, args.step, args.attempt),
    )


def verify_artifacts(attempt):
    if attempt["status"] != "verified" or not attempt["artifacts"]:
        raise ValueError("The attempt has no finished artifact list to verify.")
    changes = []
    for saved in attempt["artifacts"]:
        path = saved["path"]
        try:
            current = artifact_receipt(path)
        except (OSError, ValueError) as error:
            changes.append({"path": path, "error": str(error)})
            continue
        if (current["bytes"], current["sha256"]) != (saved["bytes"], saved["sha256"]):
            changes.append({"path": path, "expected": saved["sha256"], "actual": current["sha256"]})
    return {"artifacts_match": not changes, "checked": len(attempt["artifacts"]), "issues": changes}


def ensure_schema(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS attempts (
            step TEXT NOT NULL, attempt TEXT NOT NULL, status TEXT NOT NULL,
            begin_reason TEXT NOT NULL, end_reason TEXT NOT NULL DEFAULT '',
            started_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, ended_utc TEXT,
            artifacts TEXT NOT NULL DEFAULT '[]', input_manifest TEXT, PRIMARY KEY (step, attempt)
        )
    """)
    if "input_manifest" not in {column["name"] for column in db.execute("PRAGMA table_info(attempts)")}:
        db.execute("ALTER TABLE attempts ADD COLUMN input_manifest TEXT")
    db.execute("""
        CREATE TABLE IF NOT EXISTS frames (
            step TEXT NOT NULL, attempt TEXT NOT NULL, frame INTEGER NOT NULL,
            artifact TEXT NOT NULL, PRIMARY KEY (step, attempt, frame)
        )
    """)


def run(args):
    ledger = args.receipt_dir / "step_receipts.sqlite3"
    if args.action == "begin":
        args.receipt_dir.mkdir(parents=True, exist_ok=True)
    elif not ledger.is_file():
        raise ValueError(f"No receipt database at {ledger}")
    write_action = args.action in ("begin", "finish", "fail", "frame-record")
    database = ledger if write_action else ledger.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(database, uri=not write_action, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        if write_action:
            db.execute("BEGIN IMMEDIATE")
            ensure_schema(db)
        args_inputs = getattr(args, "inputs", None)
        binding = input_binding(args_inputs, check_files=args.action != "fail")
        previous = None
        if args.action != "show":
            previous = db.execute(
                "SELECT * FROM attempts WHERE step=? AND attempt=?", (args.step, args.attempt)
            ).fetchone()
        result = {}
        success = True
        if args.action == "frame-record":
            result = record_frame(db, args, previous, binding)
        elif args.action == "sequence":
            result, _ = sequence_state(db, args, previous, binding)
            success = result["complete"] if args.complete else (result["resumable"] or result["complete"])
        elif args.action == "verify":
            if previous is None:
                raise ValueError("No such attempt for this step.")
            binding_matches(previous, binding)
            attempt = dict(previous, artifacts=json.loads(previous["artifacts"]))
            if binding is not None and "sequence" in binding["context"]:
                state, _ = sequence_state(db, args, previous, binding)
                if not state["complete"]:
                    raise ValueError("The registered frame sequence is incomplete or conflicts with current outputs.")
            result = {"step": args.step, "attempt": args.attempt, **verify_artifacts(attempt)}
            success = result["artifacts_match"]
        else:
            if args.action == "begin":
                result["start_operation"] = begin(db, args, previous, binding)
            elif args.action in ("finish", "fail"):
                receipts = []
                if previous:
                    binding_matches(previous, binding)
                if args.action == "finish":
                    if binding is not None and "sequence" in binding["context"]:
                        state, receipts = sequence_state(db, args, previous, binding)
                        if not state["complete"]:
                            raise ValueError("Cannot finish without the entire verified frame sequence.")
                    # External operations check their result content and logs before finishing.
                    paths = {path.resolve(strict=True) for path in args.artifact}
                    if not paths and not receipts:
                        raise ValueError("Finish requires at least one validated artifact.")
                    all_receipts = {Path(item["path"]): item for item in receipts}
                    for path in paths - all_receipts.keys():
                        all_receipts[path] = artifact_receipt(path)
                    receipts = [item for _, item in sorted(all_receipts.items())]
                complete(db, args, previous, receipts)
            history = [dict(row) for row in db.execute(
                "SELECT * FROM attempts WHERE step=? ORDER BY rowid", (args.step,)
            )]
            if not history:
                raise ValueError(f"No receipts for step {args.step!r}")
            for row in history:
                row["artifacts"] = json.loads(row["artifacts"])
                saved = row.pop("input_manifest", None)
                if saved is not None:
                    manifest = json.loads(saved)
                    row["input_manifest"] = manifest
                    row["binding_sha256"] = binding_sha(manifest)
            result["attempts"] = history
    print(json.dumps(result, indent=2))
    return success


def nonblank(text):
    if not text.strip():
        raise argparse.ArgumentTypeError("value must contain text")
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("begin", "finish", "fail", "show", "verify", "frame-record", "sequence"):
        command = commands.add_parser(action)
        command.add_argument("receipt_dir", type=Path)
        command.add_argument("step", type=nonblank)
        if action != "show":
            command.add_argument("--attempt", required=True, type=nonblank)
            command.add_argument("--inputs", type=Path, required=action in ("frame-record", "sequence"))
        if action == "begin":
            command.add_argument("--reason", default="")
        elif action == "fail":
            command.add_argument("--reason", required=True, type=nonblank)
        elif action == "finish":
            command.add_argument("--artifact", action="append", default=[], type=Path)
        elif action == "frame-record":
            command.add_argument("--frame", required=True, type=int)
            command.add_argument("--artifact", required=True, type=Path)
        elif action == "sequence":
            command.add_argument("--complete", action="store_true")
    try:
        if not run(parser.parse_args()):
            parser.exit(1)
    except (OSError, ValueError, TypeError, ImportError, sqlite3.Error) as error:
        parser.exit(1, json.dumps({"error": str(error)}, ensure_ascii=True) + "\n")


if __name__ == "__main__":
    main()
