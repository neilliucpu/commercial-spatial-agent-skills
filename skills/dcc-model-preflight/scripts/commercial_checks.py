"""Evaluate a project-pinned commercial scope. Host readers supply evidence, never guessed settings."""
import argparse
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import re
import sys

from evidence import Files, digest, keys, read, write

STAGES = {"diagnostic", "render", "deliver"}
RF = {"RF-1", "RF-2", "RF-3", "RF-4"}
ASSET = {"asset_status": "READY", "license_status": "cleared", "file_safety": "cleared"}
LITE = {"visible_core_ids": "id_set", "window_frame_readable": "boolean", "day_patch_hard_clipped": "boolean"}
CATEGORIES = set("LGT CHR SFA TBL PLT EQP CLD SAN HDW PKG PRP TEX DSP".split())
PILOT = re.compile(r"iou|delta[_ -]?e|core_ratio|pool_ratio|clipping_ratio|gradient_width|b_star|density_pct", re.I)
ID = re.compile(r"AST_([A-Z]{3})_[A-Z0-9]{3,6}_[0-9]{2}")
LOCKED = {"license_status", "file_safety", "asset_status", "site_measurement"}
ROUTE = {"RF-1": "Reselect / Recompose", "RF-2": "Construction & Section", "RF-3": "Effective Material & Color Chain", "RF-4": "Rearrange Merchandising",
         "LT-lite": "Local Swatch & Circuit", "LT-A": "Fixture Placement, Source & Target", "LT-B": "Raw Render / VFB / Delivery Output",
         "asset": "Asset Selection & Intake", "R1": "Product / Proxy Binding", "R2": "Section & Reveal Seam",
         "R3": "Native Engineering Geometry", "R4": "Camera & Vertical Alignment"}
ERRORS = (ValueError, KeyError, TypeError, OSError, IndexError, OverflowError)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def strings(value, name, empty=False):
    require(isinstance(value, list) and (empty or value) and
            all(isinstance(x, str) and x.strip() for x in value) and len(set(value)) == len(value),
            name + " must be a list of unique IDs")
    return value


def value_ok(kind, value):
    if kind == "integer":
        return type(value) is int and value >= 0
    if kind == "boolean":
        return type(value) is bool
    if kind == "enum":
        return isinstance(value, str) and bool(value.strip())
    if kind == "id_set":
        return (isinstance(value, list) and all(isinstance(i, str) and i.strip() for i in value)
                and len(set(value)) == len(value))
    if kind == "number":
        return type(value) in (int, float) and math.isfinite(value)
    return False


def pointer(value, selector):
    require(isinstance(selector, str) and selector.startswith("/"), "native evidence needs JSON pointer")
    for raw in selector[1:].split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        value = value[int(key)] if isinstance(value, list) and key.isdecimal() else value[key]
    return value


def load_bound(path, files):
    raw = path.read_bytes()
    seen = hashlib.sha256(raw).hexdigest()
    require(files.checked.get(path, seen) == seen, "file changed during verification: " + str(path))
    files.checked[path] = seen
    return json.loads(raw.decode("utf-8-sig"))


def index_plan(doc):
    views = strings(doc["views"], "views")
    lighting = strings(doc["lighting_views"], "lighting_views", empty=True)
    require(set(lighting) <= set(views), "unknown lighting view")
    objects = keys(doc["objects"], "business_id")
    require(objects, "commercial scope has no objects")
    alias = {}
    native = {}
    for bid, obj in objects.items():
        # Existing non-AST building identifiers may survive a migration.
        match = ID.fullmatch(bid)
        require((match and match[1] in CATEGORIES) or (not bid.startswith("AST_") and obj.get("legacy_id") is True),
                "invalid permanent business ID: " + bid)
        require(obj["category"] in CATEGORIES and obj["tier"] in ("Hero", "Mid", "Bg"), "invalid category or tier")
        require(type(obj["required_asset"]) is bool and obj["reference_mode"] in ("match_ref", "design_free"),
                "missing asset scope or reference intent")
        require(set(strings(obj["views"], "object.views")) <= set(views), "object view outside project")
        per_view = obj.get("tiers_by_view", {})
        require(isinstance(per_view, dict) and set(per_view) <= set(obj["views"]) and
                all(t in ("Hero", "Mid", "Bg") for t in per_view.values()), "invalid per-view tier")
        for label in [bid] + strings(obj.get("aliases", []), "aliases", empty=True):
            require(label not in alias, "business ID / old alias collision: " + label)
            alias[label] = bid
        if obj.get("native_id"):
            nid = obj["native_id"]
            require(isinstance(nid, str) and nid not in native, "native instance bound to multiple IDs")
            native[nid] = bid
    questions = keys(doc["questions"])
    for qid, q in questions.items():
        business = alias.get(q["business_id"])
        require(business is not None and q["view_id"] in objects[business]["views"], "question scope mismatch: " + qid)
        require(q["rule"] in ROUTE and isinstance(q["field"], str) and q["field"], "invalid question: " + qid)
        require(set(strings(q["stages"], "question.stages")) <= STAGES and type(q["required"]) is bool,
                "invalid question stages or requirement")
        applicable = q.get("applicable", True)
        require(type(applicable) is bool, "applicability must be boolean")
        if not applicable:
            require(isinstance(q.get("applicability_reason"), str) and q["applicability_reason"].strip(),
                    "inapplicable field needs approved reason")
        require(q["type"] in ("boolean","integer","id_set","enum","number"), "unsupported question type")
        require(q.get("expected") is None or value_ok(q["type"], q["expected"]), "bad expected value: " + qid)
        if q["rule"] == "LT-lite" and q["field"] in LITE:
            require(q["type"] == LITE[q["field"]], "wrong LT-lite field type")
        if q["rule"] == "asset" and q["field"] in ASSET:
            require(q["type"] == "enum" and q["expected"] == ASSET[q["field"]], "asset approval target mismatch")
        if q["rule"] == "R1" and q["field"] in ("proxy_bound", "proxy_hero_crop"):
            require(q["type"] == "boolean" and q["expected"] is True, "proxy verification must establish presence")
        q["business_id"] = business
    return views, objects, questions, alias


def geometry_measure(q):
    return q["type"] == "number" and (q["rule"], q["field"]) in {
        ("R2", "edge_radius_mm"), ("R2", "gap_mm"), ("R3", "gap_mm"), ("R3", "penetration_mm"),
        ("R4", "vertical_deviation_deg")}


def nonbinding(q):
    return (q.get("observation_only") is True or bool(PILOT.search(q["field"])) or
            (q["type"] == "number" and not geometry_measure(q)))


def geometry_interval(q, files):
    detail = q.get("geometry")
    require(isinstance(detail, dict), "geometric measurement requires frozen scope and units")
    field = q["field"]
    require(detail.get("unit") == ("deg" if field.endswith("_deg") else "mm"), "geometric unit mismatch")
    if q["rule"] == "R3":
        relation = detail.get("relation")
        require(relation in ("support","clash","design_gap","allowed_embed"), "R3 relationship not classified")
        require(field == ("gap_mm" if relation in ("support","design_gap") else "penetration_mm"),
                "R3 field differs from relationship")
    if detail.get("approved_range") is not None:
        lo, hi = detail["approved_range"]
        require(value_ok("number",lo) and value_ok("number",hi) and 0 <= lo <= hi and
                "allowance" in q["dependencies"], "approved range requires pinned allowance and finite endpoints")
        return lo, hi
    require(detail.get("profile") == "L2", "L3/L4 require approved dimensional range")
    if q["rule"] == "R3":
        require(relation in ("support","clash"), "design gap or embed requires its approved range")
        return (0, 2) if relation == "support" else (0, 3)
    if q["rule"] == "R4":
        require(detail.get("verticals_required") is True, "approved camera vertical intent missing")
        return 0, 1
    if field == "gap_mm":
        require(detail.get("joint") in ("cabinet","tile_stone"), "default gap needs joint type")
        return (2, 3) if detail["joint"] == "cabinet" else (1.5, 2)
    part = q["dependencies"].get("section")
    require(detail.get("edge") == "visible_solid" and part, "edge needs eligible effective section")
    thickness = pointer(files.document(files.check(part)), detail.get("thickness_pointer"))
    require(value_ok("number",thickness) and thickness > 0, "effective section thickness unknown")
    if thickness < 4.5:
        return 0, thickness/3
    return 1.5, min(3, thickness/3) if thickness < 10 else 3


def result(q, status, reason, applicable=True):
    return {"question_id": q["id"], "business_id": q["business_id"], "view_id": q["view_id"], "rule": q["rule"],
            "field": q["field"], "required": q["required"], "expected": q.get("expected"), "applicable": applicable,
            "result": status, "reason": reason, "repair_owner": ROUTE[q["rule"]],
            "action_blocked": applicable and q["required"] and status != "PASS" and not nonbinding(q)}


def observation(q, obs, source_model, current, files, scene, obj, stage, final_images):
    if not q.get("applicable", True):
        row = result(q, "UNCHECKED", q["applicability_reason"], False)
        if "scope_exclusion" in q:
            row["scope_exclusion"] = q["scope_exclusion"]
            row["scope_exclusion_verified"] = approved_rule_exclusion(q, stage, files)
        return row
    if obs is None:
        return result(q, "UNCHECKED", "missing independent observation")
    require(obs.get("business_id") == q["business_id"] and obs.get("view_id") == q["view_id"] and
            obs.get("stage") == stage, "receipt object/view/stage mismatch")
    require(obs.get("method") in ("manual", "native") and isinstance(obs.get("observer"), str) and obs["observer"].strip(),
            "observer/method missing")
    deps = q.get("dependencies")
    require(isinstance(deps, dict) and deps, "missing dependency scope")
    pinned = {}
    for key, ref in deps.items():
        files.check(ref)
        pinned[key] = ref["sha256"]
    if q["rule"] == "R1" and q["field"] == "proxy_bound":
        require({"proxy", "binding"} <= pinned.keys(), "true proxy requires actual dependency and native binding")
    require(obs.get("dependency_sha256") == pinned, "receipt dependency scope/version mismatch")
    if source_model != current:
        require(q.get("reuse_native_geometry") is True and q["rule"] in ("RF-1","RF-2") and scene and
                obj.get("native_id") in scene.objects and obs.get("method") == "native",
                "observation model SHA mismatch")
        from workflow import fingerprint
        # A mesh leaf may reuse a native-only reading across unrelated revisions. Assemblies require fresh coverage.
        node = scene.objects[obj["native_id"]]
        require(node.get("mesh") is not None and not any(row.get("parent") == node["id"] for row in scene.objects.values()) and
                obs.get("object_fingerprint") == fingerprint(scene, node), "local native fingerprint changed/unavailable")
    raw = obs.get("observed")
    if raw is None:
        return result(q, "UNCHECKED", str(obs.get("unknown_reason") or "no measured value"))
    require(value_ok(q["type"], raw), "invalid observed type (bool/int/null are distinct)")
    evidence = files.check(obs["evidence"])
    if obs["method"] == "native":
        doc = files.document(evidence)
        require(obs["evidence"]["sha256"] in pinned.values(), "native reading not bound to a frozen evidence source")
        if isinstance(doc, dict) and doc.get("model_sha256"):
            require(doc["model_sha256"] == source_model, "native document belongs to another model")
        actual = pointer(doc, obs.get("pointer"))
        require(value_ok(q["type"], actual) and actual == raw, "native pointer disagrees with reported value")
    else:
        require(isinstance(obs.get("location"), str) and obs["location"].strip(), "manual reading needs evidence location")
    if q["rule"] == "RF-2" and q.get("requires_geometry") is True:
        require(obs.get("evidence_kind") in ("native_geometry", "native_section") and
                (obs["method"] == "native" or obs["evidence_kind"] == "native_section"),
                "surface pixels cannot prove required geometry")
    if stage == "deliver" and (q["rule"] in ("LT-lite","LT-B") or q["field"] == "proxy_hero_crop") and final_images is not None:
        target_image = final_images.get(q["view_id"], set())
        direct = obs["evidence"]["sha256"] in target_image
        native_pixels = obs["method"] == "native" and isinstance(doc, dict) and doc.get("source_image_sha256") in target_image
        require(direct or native_pixels, "reading must use actual delivered view pixels")
    if geometry_measure(q) and not nonbinding(q):
        low, high = geometry_interval(q, files)
        valid = low <= raw <= high
        detail = q["geometry"]
        if q["field"] == "edge_radius_mm" and low == 0 and detail.get("approved_range") is None:
            valid = valid and raw > 0
        row = result(q, "PASS" if valid else "FAIL", "measured geometric interval: "+str((low,high)))
        row["accepted_interval"] = [low, high]
    elif q.get("expected") is None or nonbinding(q):
        row = result(q, "UNCHECKED", "observation only; no calibrated decision", True)
        if q.get("expected") is None and not nonbinding(q):
            row["reason"] = "approved reference value unavailable"
    else:
        equal = set(raw) == set(q["expected"]) if q["type"] == "id_set" else raw == q["expected"]
        row = result(q, "PASS" if equal else "FAIL", "matches approved field" if equal else "differs from approved field")
    row.update(observed=raw, observer=obs["observer"], method=obs["method"], evidence=obs["evidence"],
               location=obs.get("pointer") or obs.get("location"), dependency_sha256=pinned)
    return row


def approved_rule_exclusion(q, stage, files):
    """A frozen field-level N/A does not by itself remove a whole mandatory rule."""
    exclusion = q.get("scope_exclusion")
    if not isinstance(exclusion, dict) or q.get("applicable", True):
        return False
    if q["rule"] not in {"RF-1", "RF-2", "RF-3", "LT-A", "LT-B"}:
        return False
    try:
        scope = "entire_view_rule" if q["rule"].startswith("LT-") else "entire_rule"
        # The original signed source may be a drawing, PDF or approval record.
        # The frozen contract maps that source to one subject, view, rule and stage.
        if not (exclusion.get("business_id") == q["business_id"] and exclusion.get("view_id") == q["view_id"]
                and exclusion.get("rule") == q["rule"] and stage in strings(exclusion["stages"], "exclusion stages")
                and set(exclusion["stages"]) <= set(q["stages"]) and exclusion.get("scope") == scope
                and all(isinstance(exclusion.get(k), str) and exclusion[k].strip()
                        for k in ("approval_id", "signed_by", "revision", "reason"))):
            return False
        files.check(exclusion["source"])
        return True
    except ERRORS:
        return False


def coverage(doc, objects, selected, questions, stage, files):
    rows = []
    def missing(bid, view, rule, field):
        q = {"id": "coverage/"+view+"/"+bid+"/"+rule+"/"+field, "business_id": bid, "view_id": view,
             "rule": rule, "field": field, "type": "enum", "required": True}
        rows.append(result(q, "UNCHECKED", "required scope lacks an applicable question or approved exclusion at "+stage))
    declared, applicable, exclusions = set(), set(), set()
    for q in questions:
        if not q["required"] or nonbinding(q):
            continue
        key = (q["business_id"], q["view_id"], q["rule"], q["field"])
        declared.add(key)
        if q.get("applicable", True):
            applicable.add(key)
        elif approved_rule_exclusion(q, stage, files):
            exclusions.add(key[:3])
    groups = {key[:3] for key in applicable} | exclusions
    # Some reference objects have no merchandising obligation (e.g. an empty display).
    groups.update(key[:3] for key in declared if key[2] == "RF-4")
    for bid, obj in objects.items():
        for view in selected & set(obj["views"]):
            tier = obj.get("tiers_by_view", {}).get(view, obj["tier"])
            if obj["reference_mode"] == "match_ref":
                levels = RF if tier == "Hero" else {"RF-1","RF-3"} if tier == "Mid" else set()
                for rule in sorted(levels):
                    if (bid, view, rule) not in groups:
                        missing(bid, view, rule, "coverage")
            if obj["required_asset"]:
                for field in ASSET:
                    if (bid, view, "asset", field) not in declared:
                        missing(bid, view, "asset", field)
            if tier == "Hero" and obj.get("representation") == "proxy":
                for field in (["proxy_bound", "proxy_hero_crop"] if stage == "deliver" else ["proxy_bound"]):
                    if (bid, view, "R1", field) not in applicable:
                        missing(bid, view, "R1", field)
    for view in selected & set(doc["lighting_views"]):
        for field in LITE:
            if not any(v == view and r == "LT-lite" and f == field for _, v, r, f in declared):
                missing("lighting", view, "LT-lite", field)
        for rule in ("LT-A", "LT-B"):
            if not any(v == view and r == rule for _, v, r in groups):
                missing("lighting", view, rule, "coverage")
    return rows


def waiver(q, obs, row, stage, files, current):
    if not obs or "waiver" not in obs or not row["action_blocked"]:
        return
    try:
        require(row["result"] == "UNCHECKED" and q["field"] not in LOCKED and q["rule"] != "asset" and
                q.get("waivable") is True and q.get("use") == "L2", "criterion cannot be waived")
        w = files.document(files.check(obs["waiver"]))
        require(w.get("question_id") == q["id"] and w.get("business_id") == q["business_id"] and
                w.get("view_id") == q["view_id"] and w.get("stage") == stage and w.get("model_sha256") == current,
                "waiver scope differs")
        for key in ("signed_by", "allowed_use", "remaining_risk", "unknown_reason", "retest_owner"):
            require(isinstance(w.get(key), str) and w[key].strip(), "waiver metadata missing: " + key)
        require(q.get("authorized_signer") == w["signed_by"], "signer outside approved authority")
        signed = date.fromisoformat(w["signed_on"])
        expiry = date.fromisoformat(w["expires_on"])
        due = date.fromisoformat(w["retest_due"])
        require(signed <= date.today() <= expiry and signed <= due <= expiry, "expired/incomplete waiver")
        files.check(w["signature_evidence"])
        files.check(w["compensating_evidence"])
        row.update(action_blocked=False, waiver=obs["waiver"], disposition="conditionally_authorized")
    except ERRORS as exc:
        row["waiver_rejected"] = str(exc)


def evaluate(path, model, stage="diagnostic", view=None, scene=None, final_images=None, required_views=None):
    path = Path(path).resolve()
    files = Files(path.parent)
    out = {"schema": "dcc-commercial-check/1", "stage": stage, "model_sha256": None,
           "allowed": False, "result": "UNCHECKED", "rows": [], "blocking_ids": []}
    try:
        require(stage in STAGES, "unknown commercial stage")
        current = scene.sha if scene is not None else digest(model)
        out["model_sha256"] = current
        doc = load_bound(path, files)
        require(doc["schema"] == "dcc-commercial/1" and doc["model_sha256"] == current,
                "commercial contract is missing or bound to another model")
        out["contract_sha256"] = files.checked[path]
        files.check(doc["approval"])
        views, objects, questions, aliases = index_plan(doc)
        asked = set(views) if view is None else {view}
        require(asked <= set(views), "view missing from approved commercial scope")
        if required_views:
            require(set(required_views) == asked, "job/commercial view coverage differs")
        require(all(any(v in o["views"] for o in objects.values()) for v in asked), "view has no object scope")
        out["views"] = sorted(asked)
        out["identity_index"] = aliases
        out["object_categories"] = {key: obj["category"] for key, obj in objects.items()}
        out["legacy_aliases"] = [{"alias": name, "business_id": bid, "category": objects[bid]["category"],
                                  "representation_hint": "proxy" if name.lower().endswith("__proxy") else None}
                                 for name, bid in aliases.items() if name != bid]
        planned = [q for q in questions.values() if stage in q["stages"] and q["view_id"] in asked]
        rows = coverage(doc, objects, asked, planned, stage, files)
        obs_by_id, source_model, source_error = {}, None, None
        try:
            receipt_file = doc["receipts"][stage]
            receipt_path = (path.parent / receipt_file).resolve()
            receipt = load_bound(receipt_path, files)
            require(receipt["schema"] == "dcc-commercial-observations/1", "unexpected observation schema")
            source_model = receipt["model_sha256"]
            obs_by_id = keys(receipt["rows"], "question_id")
            require(set(obs_by_id) <= set(questions), "receipt has unregistered question")
        except ERRORS as exc:
            source_error = str(exc)
            obs_by_id = {}
        for q in planned:
            obs = obs_by_id.get(q["id"])
            obj = objects[q["business_id"]]
            try:
                if q["rule"] == "asset" and obj["required_asset"] and q["field"] in ASSET:
                    require(q.get("applicable", True), "required asset clearance cannot be marked inapplicable")
                if obs and (obs.get("method") == "manual") and q["rule"] in RF | {"LT-lite","LT-B"}:
                    require(obs.get("observer") not in doc.get("producer_ids", []), "producer cannot grade own output")
                row = observation(q, obs, source_model, current, files, scene, obj, stage, final_images)
                if source_error and row["applicable"]:
                    row["reason"] = source_error
                if q["rule"] == "asset" and q["field"] == "asset_status" and row["result"] == "PASS" and scene:
                    nid = obj.get("native_id")
                    if not nid:
                        row = result(q, "UNCHECKED", "required asset lacks native instance binding")
                    elif nid not in scene.objects or not scene.objects[nid]["visible"]:
                        row = result(q, "FAIL", "required native instance absent or hidden")
            except ERRORS as exc:
                row = result(q, "UNCHECKED", str(exc))
            waiver(q, obs, row, stage, files, current)
            rows.append(row)
        require(rows, "commercial scope selected no question; declare explicit scoped applicability")
        require(all(digest(f) == sha for f, sha in files.checked.items()), "evidence changed while being read")
        out["rows"] = rows
        out["blocking_ids"] = [r["question_id"] for r in rows if r["action_blocked"]]
        statuses = [r["result"] for r in rows if r["applicable"] and r["required"] and
                    not (r["question_id"] in questions and nonbinding(questions[r["question_id"]]))]
        out["result"] = "FAIL" if "FAIL" in statuses else "UNCHECKED" if "UNCHECKED" in statuses or not statuses else "PASS"
        out["allowed"] = not out["blocking_ids"]
    except ERRORS as exc:
        out.update(allowed=False, result="UNCHECKED", error=str(exc), blocking_ids=["contract"])
    return out, files


def attach(report, scene, audit, stage, explicit=None, view=None, production=False, final_images=None,
           required_views=None, mandatory=False):
    """A legacy project has no commercial declaration. A declared contract cannot silently disappear."""
    pinned = []
    for owner, data in ((scene, scene.data), (audit, audit.doc if audit else {})):
        if "commercial" in data:
            pinned.append(owner.files.check(data["commercial"]))
    if explicit is None and not pinned:
        require(not (mandatory or scene.data.get("commercial_required") is True or
                     (audit and audit.doc.get("commercial_required") is True)), "declared commercial scope is missing")
        return
    selected = Path(explicit).resolve() if explicit is not None else pinned[0]
    require(all(p == selected for p in pinned), "commercial scope differs from scene/audit pin")
    require(not production or pinned, "formal gate needs a project-pinned commercial contract")
    payload, files = evaluate(selected, scene.model, stage, view, scene, final_images, required_views)
    for f, sha in files.checked.items():
        require(scene.files.checked.get(f, sha) == sha, "conflicting commercial evidence hash")
        scene.files.checked[f] = sha
    report["commercial"] = payload
    native_rows = []
    translations = {"PASS": "PASS", "FAIL": "FAIL", "UNCHECKED": "UNCHECKED"}
    for row in payload["rows"]:
        native = dict(status=translations[row["result"]], priority="P0" if row["action_blocked"] else "P2",
                      objects=[row["business_id"]], inspection_key=row["question_id"]+"/"+row["view_id"],
                      reason=row["reason"], commercial=row)
        native_rows.append(native)
        if row["action_blocked"]:
            report["blockers"].append(dict(native, rule="commercial"))
    if payload.get("error"):
        report["blockers"].append(dict(rule="commercial", priority="P0", reason=payload["error"]))
    report["checks"]["commercial"] = dict(name="Assets / Reference Fidelity / Lighting", status=translations[payload["result"]],
        rows=native_rows, scope_count=len(native_rows), failures=[n for n in native_rows if n["status"]=="FAIL"],
        coverage_error=payload.get("error"), verified_rows=sum(n["status"] == "PASS" for n in native_rows))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate frozen commercial questions against versioned observations")
    parser.add_argument("--contract", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--stage", choices=sorted(STAGES), default="diagnostic")
    parser.add_argument("--view")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    payload, _ = evaluate(args.contract, args.model, args.stage, args.view)
    # This CLI inspects evidence only. Production job authorization always belongs to preflight.py gate.
    payload["scope"] = "evidence_review_only"
    write(args.out, payload)
    print(json.dumps({"result": payload["result"], "blocked": len(payload["blocking_ids"]),
                      "error": payload.get("error")}, ensure_ascii=False))
    return 0 if payload["allowed"] else 2


if __name__ == "__main__":
    sys.exit(main())
