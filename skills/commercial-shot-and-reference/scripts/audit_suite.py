"""Audit coverage of a reference-matching job, including evidence for declaring final delivery."""

import argparse
import hashlib
import json
import sys
from pathlib import Path


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_suite(job, base, final=False):
    missing = []
    if job.get("intent") in {"style", "no_reference"}:
        return ["Style borrowing or no-reference mode; verify against the design brief."], []
    if job.get("intent") not in {"exact", "exact_or_equivalent"}:
        return [], ["Confirm whether the user requires exact replication (or aesthetic_equivalent fallback) or style borrowing only."]
    refs = job.get("references", [])
    views = job.get("views", {})
    targets = {}
    files_seen = set()
    images_seen = set()
    if not refs:
        missing.append("Missing reference inventory.")
    for ref in refs:
        path = (base / ref["file"]).resolve()
        if not path.is_file() or path in files_seen:
            missing.append(f"Reference file missing or duplicated in manifest: {path}")
        files_seen.add(path)
        if ref.get("role") == "target":
            if ref["view"] in targets:
                missing.append(f"{ref['view']} has multiple target references; specify the authoritative revision.")
            targets[ref["view"]] = path
        if ref.get("role") not in {"target", "duplicate", "revision", "material_source"} or ref.get("view") not in views:
            missing.append(f"Reference is not mapped to a valid view or revision: {path.name}")
    for name, view in views.items():
        if name not in targets:
            missing.append(f"{name} is missing a target reference.")
        for key in ("native_render", "render_receipt", "material_evidence"):
            val = view.get(key)
            if not val or not (base / val).is_file():
                missing.append(f"{name} is missing {key} file.")
        native = view.get("native_render") or ""
        native_path = base / native
        sig = None
        if native and native_path.is_file():
            sig = fingerprint(native_path)
            if sig in images_seen:
                missing.append(f"{name} references identical render bytes as another view.")
            images_seen.add(sig)
            receipt_path = base / (view.get("render_receipt") or "")
            if receipt_path.suffix.lower() == ".json" and receipt_path.is_file():
                receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
                if receipt.get("output_sha256") and receipt["output_sha256"] != sig:
                    missing.append(f"{name} native render SHA-256 does not match render_receipt.")
                if view.get("camera") and receipt.get("camera") != view["camera"]:
                    missing.append(f"{name} render_receipt camera does not match target camera.")
                if final and job.get("final_min_long_edge") and max(receipt.get("size") or [0]) < job["final_min_long_edge"]:
                    missing.append(f"{name} render_receipt resolution is below final_min_long_edge.")
        for key in ("local_library_check", "visible_materials", "visual_findings"):
            if not view.get(key):
                missing.append(f"{name} is missing {key}.")
        if view.get("match_mode") == "aesthetic_equivalent" or view.get("aesthetic_report"):
            rep_rel = view.get("aesthetic_report")
            if not rep_rel or not (base / rep_rel).is_file():
                missing.append(f"{name} uses aesthetic_equivalent mode but is missing aesthetic_report.")
            else:
                rep = json.loads((base / rep_rel).read_text(encoding="utf-8-sig"))
                inputs = rep.get("inputs")
                if inputs is not None:
                    if sig and inputs.get("render", {}).get("sha256") != sig:
                        missing.append(f"{name} aesthetic_report references a different render version.")
                    ref_path = targets.get(name)
                    if ref_path and ref_path.is_file() and inputs.get("reference", {}).get("sha256") != fingerprint(ref_path):
                        missing.append(f"{name} aesthetic_report references a different target reference.")
                    if final and not inputs.get("roi", {}).get("sha256"):
                        missing.append(f"{name} aesthetic_report is missing ROI spec SHA-256.")
                elif final:
                    missing.append(f"{name} aesthetic_report is missing input SHA-256 fingerprints; recompute from current render.")
                check = rep.get("crude_imitation_check", {})
                if check.get("veto"):
                    missing.append(f"{name} triggered crude-imitation veto: {check.get('reasons')}")
                if final and not rep.get("passed"):
                    missing.append(f"{name} aesthetic_equivalent score pending review: {rep.get('holistic_score')}, {check.get('appearance_deviations', [])}")
        if final and (view.get("visual_review") != "pass" or view.get("quality") != "final"):
            missing.append(f"{name} is missing final quality and visual_review pass status.")
    if not views:
        missing.append("No views registered.")
    for source in job.get("input_files", []):
        if (base / source).resolve() not in files_seen:
            missing.append(f"Unregistered input reference: {source}")
    return [f"References: {len(refs)}, target views: {len(targets)}, unique renders: {len(images_seen)}."], missing


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--final", action="store_true")
    args = parser.parse_args()
    summary, missing = inspect_suite(json.loads(args.manifest.read_text(encoding="utf-8-sig")),
                                     args.manifest.resolve().parent, args.final)
    print("\n".join(summary + missing))
    raise SystemExit(bool(missing))
