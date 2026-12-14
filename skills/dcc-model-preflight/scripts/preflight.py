"""Native scene preflight, fixed change batches, and fresh render gate (noninteractive)."""
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

from evidence import Audit, Files, Scene, RULES, PASS, FAIL, UNKNOWN, bounds, digest, keys, read, vec, write
from commercial_checks import attach as attach_commercial
from workflow import impact, make_plan, reconcile, requires_organization
from geometry_checks import APERTURE_RULE, evaluate_apertures
from organization_checks import evaluate as evaluate_organization
from render_job import FORMATS, RenderJob, file_ref
from seam_checks import BLENDER_JOB_CONTEXT, RULE as SEAM_RULE, evaluate as evaluate_finish_seams

def issue_id(rule,row):
    key=[rule,sorted(row.get("objects",[])),row.get("inspection_key",row.get("part",""))]
    return "MC-"+hashlib.sha256(json.dumps(key,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()[:12].upper()

def issues(report,previous=None,delivering=False):
    active={}
    for rule,v in report.get("checks",{}).items():
        for row in v.get("rows",[]):
            row["mc_id"]=issue_id(rule,row)
            if row["status"]==FAIL:
                active[row["mc_id"]]=dict(row,rule=rule,state="OPEN",origin=["machine"])
    for row in report.get("visual",{}).get("findings",[]):
        uid=issue_id(row["rule"],row);row["mc_id"]=uid
        entry=active.setdefault(uid,dict(row,state="OPEN",origin=[]))
        entry["origin"].append("visual")
        entry["image"]=row["image"]
        entry["visual_sha256"]=report["visual"]["sha256"]
    if previous:
        old=previous if isinstance(previous,dict) else read(previous)
        for uid,prior in old.get("issues",{}).items():
            if uid in active:continue
            key=prior["rule"];entry=report.get("checks",{}).get(key,{})
            proof=next((r for r in entry.get("rows",[]) if r["mc_id"]==uid and r["status"]==PASS),None)
            closed=proof is not None and not entry.get("coverage_error")
            if "visual" in prior["origin"]:
                if prior.get("state")=="FIXED_VERIFIED" and old.get("model_sha256")==report.get("model_sha256") and closed:
                    active[uid]=prior
                    continue
                if delivering:
                    review=report.get("visual",{})
                    closed=closed and set(prior.get("objects",[])).issubset(review.get("objects",[])) and review.get("sha256")!=prior.get("visual_sha256")
                    if prior.get("image"):closed=closed and prior["image"]["sha256"] not in review.get("image_hashes",[])
                elif closed:
                    active[uid]=dict(prior,state="FIXED_PENDING_REVIEW")
                    continue
            active[uid]=dict(prior,state="FIXED_VERIFIED" if closed else "OPEN")
            if not closed and prior.get("priority","P0")=="P0":
                report["blockers"].append(dict(prior,reason="Prior issue still lacks same-ID re-verification",mc_id=uid))
    for v in active.values():
        v["object_names"]={k:report.get("object_names",{}).get(k,v.get("object_names",{}).get(k,k)) for k in v.get("objects",[])}
    report["issues"]=active
    report["open_count"]=sum(v["state"]=="OPEN" for v in active.values())
    report["unchecked_count"]=sum(v["status"]==UNKNOWN or bool(v.get("coverage_error")) for v in report.get("checks",{}).values())
    report["verified_issues"]=sum(v["state"]=="FIXED_VERIFIED" for v in active.values())
    for row in report.get("blockers",[]):
        row.setdefault("mc_id",issue_id(row["rule"],row))
    report["allowed"]=not report["blockers"]

def native_observations(scene):
    observed={k:[] for k in RULES};materials={m["id"]:m for m in scene.data.get("materials",[])}
    resources={}
    for key,m in materials.items():
        broken=[]
        for tex in m.get("textures") or []:
            try:scene.files.check(tex)
            except (ValueError,OSError):broken.append(tex.get("path","?"))
        if broken:resources[key]=broken
    geom=collections.defaultdict(list)
    for uid,o in scene.objects.items():
        if not o["visible"] or o.get("mesh") is None:continue
        pos=o.get("bounds_mm");where=[(x+y)/2 for x,y in zip(*pos)] if bounds(pos) else None
        def emit(rule,detail,metric,other=None):
            observed[rule].append({"id":"native:"+uid,"objects":[uid]+([other] if other else []),"position_mm":where,
                "method":detail,"metric":metric,"source":{"path":str(scene.path),"sha256":scene.dump_hash},"status":FAIL,"priority":"P0"})
        for mid in o.get("materials") or []:
            if mid not in materials or mid in resources or materials[mid].get("placeholder") is True:
                emit("material","Bound material or texture asset unavailable on native instance: "+str(mid),{"missing":1})
        if o.get("role") in ("cable_tray","hanger") and o.get("host") and o["host"] not in scene.objects:
            emit("orphans","Host reference cannot be resolved",{"orphans":1})
        # Matching geometry and pose is a candidate. Render proxies, intentional material layers
        # and copied assemblies require pair-level review; the scan reports candidates separately.
        if vec(o.get("world"),16):
            key=(scene.meshes[str(o["mesh"])]["sha256"],tuple(o["world"]))
            geom[key].append(uid)
    return observed,[grp for grp in geom.values() if len(grp)>1]

def resolve_audit(scene, auditpath):
    """Resolve scene.audit and --audit once. audit.change_plan pins a dcc-batch/1.

    A pinned batch always requires a ledger at gate time. The plan's dispositions
    determine whether organization evidence is also mandatory.
    """
    embedded = scene.data.get("audit")
    pinned = scene.files.check(embedded) if embedded is not None else None
    explicit = Path(auditpath).resolve() if auditpath is not None else None
    if pinned is not None and explicit is not None and pinned != explicit:
        raise ValueError("Explicit --audit differs from scene-bound audit")
    selected = pinned or explicit
    if selected is None:
        return None, None, None
    audit = Audit(selected, scene)
    if pinned is not None and audit.sha != embedded["sha256"]:
        raise ValueError("Scene-bound audit content changed")
    if "change_plan" not in audit.doc:
        return audit, None, None
    reference = audit.doc["change_plan"]
    plan_path = audit.files.check(reference)
    plan = audit.files.document(plan_path)
    actions = keys(plan["actions"])
    if (plan.get("schema") != "dcc-batch/1" or
            not actions or len(actions) != plan.get("planned") or
            not plan.get("before_sha256") or not plan.get("scene_sha256")):
        raise ValueError("Invalid fixed change plan bound to audit")
    return audit, plan_path, plan


def resolve_previous(audit, explicit):
    if audit is None or "previous_check" not in audit.doc:
        return explicit
    path = audit.files.check(audit.doc["previous_check"])
    if explicit and Path(explicit).resolve() != path:
        raise ValueError("Previous check report disagrees with audit binding")
    return audit.files.document(path)


def scan(scene, auditpath=None, require_organization=False, previous=None, commercial=None, require_commercial=False):
    try:
        audit, _, plan = resolve_audit(scene, auditpath)
        prior = resolve_previous(audit, previous)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        return check_scene(scene, None, None, require_organization, str(error))
    report = check_scene(scene, audit, plan, require_organization)
    try:
        attach_commercial(report, scene, audit, "diagnostic", explicit=commercial, mandatory=require_commercial)
    except (ValueError, TypeError, KeyError, OSError, IndexError) as error:
        report["blockers"].append({"rule": "commercial", "priority": "P0", "reason": str(error)})
    report["counts"] = dict(collections.Counter(row["status"] for row in report["checks"].values()))
    issues(report, prior)
    return report


def check_scene(scene, external, plan, require_organization, error=None):
    scene.dump_hash = digest(scene.path)
    scene.change_plan = plan
    why = error or "Missing semantic scope, native narrow-phase intersection, and approved design basis"
    native,candidates=native_observations(scene)
    report={"schema":"dcc-model-check/1","model_path":str(scene.model),"model_sha256":scene.sha,
            "scene_sha256":scene.dump_hash,"host":scene.data["host"],"native_objects":len(scene.objects),
            "audit_sha256":external.sha if external else None,"checks":{}}
    blockers=[]
    coverage=scene.data.get("coverage",{})
    pairs=[("native_objects","exported_objects"),("native_visible_objects","exported_visible_objects"),
           ("native_visible_face_occurrences","exported_visible_face_occurrences")]
    coverage_ok=all(type(coverage.get(a)) is int and coverage[a]>=0 and coverage[a]==coverage.get(b) for a,b in pairs)
    coverage_ok=coverage_ok and type(coverage.get("native_unique_faces")) is int and coverage["native_unique_faces"]>0
    coverage_ok=coverage_ok and coverage.get("unrepresented_ids")==[] and coverage.get("exported_objects")==len(scene.objects)
    coverage_ok=coverage_ok and coverage.get("exported_visible_objects")==sum(o["visible"] for o in scene.objects.values())
    report["coverage"]=coverage
    if not coverage_ok:blockers.append({"rule":"coverage","priority":"P0","reason":"Host object/visible face traversal, export counts, or unrepresented IDs mismatch"})
    for rule,title in RULES.items():
        rows=[];scope_count=0;error=None
        if external:
            try:rows,scope_count=external.evaluate(rule)
            except (ValueError,TypeError,KeyError,OSError,IndexError,OverflowError) as exc:error=str(exc)
        else:error=why
        rows.extend(native[rule])
        failed=[r for r in rows if r["status"]==FAIL]
        status=FAIL if failed else UNKNOWN if error else PASS
        if error:blockers.append({"rule":rule,"priority":"P0","reason":error,"objects":[],"status":UNKNOWN})
        blockers.extend(dict(r,rule=rule) for r in failed if r["priority"]=="P0")
        report["checks"][rule]={"name":title,"status":status,"scope_count":scope_count,"coverage_error":error,
            "verified_rows":len(rows)-len(failed),"failures":failed,"rows":rows}
    organization_plan = external.doc.get("organization") if external else None
    require_organization = (
        require_organization or (external is not None and "organization" in external.doc)
        or (plan is not None and requires_organization(plan))
    )
    organization = evaluate_organization(scene.data.get("organization"), organization_plan, require_organization)
    if organization is not None:
        report["checks"]["organization"], failures = organization
        blockers.extend(dict(row, rule="organization") for row in failures)
    finish_seams = evaluate_finish_seams(scene, external)
    if finish_seams is not None:
        report["checks"][SEAM_RULE], failures = finish_seams
        blockers.extend(dict(row, rule=SEAM_RULE) for row in failures)
    apertures = evaluate_apertures(scene, external)
    if apertures is not None:
        report["checks"][APERTURE_RULE], failures = apertures
        blockers.extend(dict(row, rule=APERTURE_RULE) for row in failures)
    report["coincident_instance_candidates"]=candidates
    report["object_names"]={uid:o.get("name",uid) for uid,o in scene.objects.items()}
    report["blockers"]=blockers;report["counts"]=dict(collections.Counter(r["status"] for r in report["checks"].values()))
    issues(report)
    return report

def visual(scene,path):
    review_path = Path(path).resolve(strict=True)
    raw = review_path.read_bytes()
    d = json.loads(raw.decode("utf-8-sig"))
    fs = Files(review_path.parent)
    if d.get("schema")!="dcc-visual/1" or d.get("model_sha256")!=scene.sha or not d.get("reviewer") or not d.get("method") or not d.get("views"):
        raise ValueError("Independent visual review lacks model freshness, method, reviewer, or images")
    out=[];covered=set();hashes=[];source_hashes=[];view_sources=[]
    for view in d["views"]:
        p=fs.check(view["image"])
        hashes.append(view["image"]["sha256"])
        source = view.get("source_image") or view["image"]
        full = not view.get("crop_xywh")
        view_sources.append({"view_id": view.get("view_id"), "camera": view.get("camera"),
                             "source": {"path": str(fs.check(source)), "sha256": source["sha256"]},
                             "full": full})
        try:
            from PIL import Image
            with Image.open(p) as im:
                if im.format not in ("PNG","JPEG","WEBP") or min(im.size)<16:raise ValueError("Invalid visual evidence image format or pixel dimensions")
                im.load()
                if view.get("source_image"):
                    from PIL import ImageChops, ImageOps, ImageStat
                    parent=fs.check(view["source_image"])
                    with Image.open(parent) as src:
                        src=ImageOps.exif_transpose(src).convert("RGBA")
                        flattened=Image.new("RGBA",src.size,(128,128,128,255));flattened.alpha_composite(src)
                        src=flattened.convert("RGB")
                        if view.get("crop_xywh"):
                            x,y,w,h=view["crop_xywh"]
                            if any(type(v)!=int for v in (x,y,w,h)) or min(w,h)<=0 or min(x,y)<0 or x+w>src.width or y+h>src.height:raise ValueError("Invalid local crop coordinates")
                            src=src.crop((x,y,x+w,y+h))
                        if abs(im.width/im.height-src.width/src.height)>2/min(im.size):raise ValueError("Review image aspect ratio disagrees with source image")
                        ref=src.resize(im.size,Image.Resampling.BICUBIC)
                        size=(min(128,im.width),min(128,im.height))
                        error=ImageChops.difference(ref.resize(size,Image.Resampling.BOX),im.convert("RGB").resize(size,Image.Resampling.BOX))
                        if max(ImageStat.Stat(error).mean)>3.0 or max(v[1] for v in error.getextrema())>24:raise ValueError("Review image pixels disagree with corresponding region of source image")
                    if not view.get("crop_xywh"):source_hashes.append(view["source_image"]["sha256"])
                else:source_hashes.append(view["image"]["sha256"])
        except ImportError as exc:raise ValueError("Image decoding requires Pillow; visual verification incomplete") from exc
        if not view.get("camera") or not str(view.get("observation","")).strip() or not isinstance(view.get("findings"),list):
            raise ValueError("Missing camera, observation, or findings list")
        objs=view.get("objects")
        if not isinstance(objs,list) or not objs or not set(objs).issubset(scene.objects):raise ValueError("View does not locate current model objects")
        covered.update(objs)
        for f in view["findings"]:
            if f.get("rule") not in RULES or not f.get("description") or not f.get("objects") or not set(f["objects"]).issubset(objs) or not vec(f.get("position_mm"),3):
                raise ValueError("Visual finding missing rule, objects, description, or position")
            # An open visual defect remains blocking unless independently measured as a tiny decor defect.
            out.append(dict(f,priority="P0",camera=view["camera"],image=view["image"]))
    if not set(d.get("required_objects",[])).issubset(covered):raise ValueError("Required visual review views omitted changed objects")
    review_sha = hashlib.sha256(raw).hexdigest()
    if digest(review_path) != review_sha or any(digest(file) != sha for file, sha in fs.checked.items()):
        raise ValueError("Visual review evidence modified during validation")
    return {"reviewer": d["reviewer"], "views": len(d["views"]), "objects": sorted(covered),
            "image_hashes": hashes, "source_hashes": source_hashes, "sha256": review_sha,
            "view_sources": view_sources, "findings": out}

def publish(report,out):
    if not report.get("checks"):
        reason="; ".join(v.get("reason","initial coverage failed") for v in report.get("blockers",[]))
        report["checks"]={k:dict(name=v,status=UNKNOWN,scope_count=0,coverage_error=reason,verified_rows=0,failures=[],rows=[]) for k,v in RULES.items()}
        report.update(open_count=0,unchecked_count=len(RULES),verified_issues=0,issues={},counts={UNKNOWN:len(RULES)})
    base=Path(out);write(base/"model-check.json",report)
    parts=["# Model Check","",f"Model SHA-256 `{report.get('model_sha256','unknown')}`","",
           "| Check | Status | Scoped Objects | Failures |","|---|---|---:|---:|"]
    for rule,r in report.get("checks",{}).items():parts.append(f"| {r['name']} | {r['status']} | {r['scope_count']} | {len(r['failures'])} |")
    parts.extend(["","Gate Verdict: "+("ALLOWED" if report.get("allowed") else "BLOCKED"),""])
    for f in report.get("blockers",[]):
        parts.append("- "+f.get("rule","gate")+" | "+str(f.get("priority","P0"))+" | "+f.get("reason",f.get("description",f.get("method","")))+" "+", ".join(f.get("objects",[]))+" "+str(f.get("position_mm","")))
    if report.get("ledger"):parts.extend(["","Fixed Batch Action Ledger `"+json.dumps(report["ledger"]["counts"],ensure_ascii=False)+"`"])
    parts.extend(["",f"MC Issues: {len(report.get('issues',{}))} total, {report.get('open_count',0)} OPEN, {report.get('verified_issues',0)} FIXED_VERIFIED, {report.get('unchecked_count',0)} UNCHECKED."])
    if report.get("issues"):
        parts.extend(["","| MC ID | Check | Status | Object Name & Native ID | Position (mm) |","|---|---|---|---|---|"])
        for uid,v in sorted(report["issues"].items()):
            name=report["checks"].get(v["rule"],{}).get("name",v["rule"])
            objects=", ".join(str(v.get("object_names",{}).get(k,k)).replace("|","/")+" `"+k.replace("|","/")+"`" for k in v.get("objects",[]))
            parts.append(f"| {uid} | {name} | {v['state']} | {objects} | {v.get('position_mm','')} |")
    write(base/"model-check.md","\n".join(parts)+"\n")

def check_plan_organization(plan, expectation, ledger):
    if plan is None or not requires_organization(plan) or not isinstance(expectation, dict):
        return  # check_scene handles missing or malformed organization evidence.
    nodes = expectation.get("nodes", {})
    resolved = {row["object"]: row["result_object"] for row in ledger["rows"]}
    for action in plan["actions"]:
        if action["action"] in ("keep", "remove"):
            continue
        fields = {key: value for key, value in action.get("expect", {}).items()
                  if key in ("parent", "name", "tag", "definition")}
        if "parent" in fields:
            fields["parent"] = resolved.get(fields["parent"], fields["parent"])
        current = resolved[action["object"]]
        if fields or action["action"] == "add":
            row = nodes.get(current)
            if not isinstance(row, dict) or not row or any(
                key not in row or row[key] != value for key, value in fields.items()
            ):
                raise ValueError("Organization expectations do not cover planned object and requirements: " + current)


def _check_seam_job(report, job, view_id):
    if job.host not in {"max", "blender"} or SEAM_RULE not in report["checks"]:
        return
    context = report["checks"][SEAM_RULE].get("native_context")
    if not isinstance(context, dict):
        raise ValueError("Formal finish-seam job lacks verified host evaluation context")
    views = [job.view(view_id)] if view_id is not None else job.views.values()
    if job.host == "blender":
        mode = context["depsgraph_mode"]
        if mode != "RENDER" and (mode != "VIEWPORT" or context["render_equivalent"] is not True):
            raise ValueError("Blender formal finish-seam job lacks RENDER evaluation or proven render-equivalent evidence")
        for view in views:
            if context["subframe"] != 0 or any(context[field] != view["settings"][field]
                                              for field in BLENDER_JOB_CONTEXT):
                raise ValueError("Blender finish-seam evaluation context does not match formal job: " + view["id"])
        return
    for view in views:
        native = view["settings"]["native"]
        if type(native.get("frame_ticks")) is not int or not isinstance(native.get("renderer_class"), str):
            raise ValueError("Max formal finish-seam job lacks native frame or actual renderer readback: " + view["id"])
        if native["frame_ticks"] != context["frame_ticks"]:
            raise ValueError("Max finish-seam evaluation frame does not match formal job: " + view["id"])
        if native["renderer_class"] != context["renderer_class"]:
            raise ValueError("Max finish-seam evaluation renderer does not match formal job: " + view["id"])


def gate(args):
    report = None
    try:
        job = RenderJob(args.job) if args.job else None
        if job is not None:
            if args.command or args.image or args.previous_check:
                raise ValueError("Formal job does not accept trailing commands, single-image overrides, or unbound previous reports")
            if args.stage == "render":
                if args.visual:
                    raise ValueError("Formal job submits per-view visual reviews at the deliver stage")
                job.view(args.view)
            elif args.view is not None:
                raise ValueError("Formal delivery must verify all views specified in the job")
            job.check_inputs()
            scene_path = job.planned_path("scene", args.scene)
            audit_path = job.planned_path("audit", args.audit)
            ledger_source = job.planned_path("ledger", args.ledger)
        else:
            if not args.scene or args.view is not None:
                raise ValueError("Preflight requires --scene; --view is only for formal render jobs")
            scene_path, audit_path, ledger_source = args.scene, args.audit, args.ledger
        scene = Scene(scene_path)
        suffix = scene.model.suffix.lower()
        label = str(scene.data["host"]).lower()
        native = None
        for host, labels in {"su": ("sketchup", "su"), "max": ("3ds max", "max"),
                             "blender": ("blender",)}.items():
            if any(label == name or label.startswith(name + " ") for name in labels):
                native = host
                break
        if job is not None and (native != job.host or suffix != FORMATS[job.host]
                                or file_ref(scene.model) != job.inputs["model"]):
            raise ValueError("Preflight host or source model disagrees with approved job")
        if job is None and (suffix in FORMATS.values() or native) and (args.command or args.stage == "deliver"):
            raise ValueError("Production rendering and delivery require a formal render job manifest")
        audit, plan_path, plan = resolve_audit(scene, audit_path)
        report = check_scene(scene, audit, plan, args.require_organization)
        report["stage"] = args.stage
        if job is not None:
            if report["scene_sha256"] != job.inputs["scene"]["sha256"] or report["audit_sha256"] != job.inputs["audit"]["sha256"]:
                raise ValueError("Scene dump or audit has drifted from approved job")
            report["render_job"] = job.binding(args.view)
        if plan_path is not None:
            report["change_plan_sha256"] = audit.files.checked[plan_path]
        ledger_files = Files(Path.cwd())
        if args.stage=="deliver" and not args.visual:raise ValueError("Missing independent visual review receipt before delivery")
        if args.stage=="deliver" and args.command:raise ValueError("Delivery stage only validates already generated files")
        if args.visual:
            review=visual(scene,args.visual);report["visual"]=review
            report["blockers"].extend(review["findings"])
        if args.stage=="deliver" and args.image:
            if digest(args.image) not in report["visual"]["source_hashes"]:raise ValueError("Delivered image disagrees with visual review source image or lacks full-frame coverage")
        if args.stage == "deliver" and job is None and not args.image:
            raise ValueError("Delivery stage requires --image to lock the formal delivered image")
        if ledger_source:
            ledger_path = Path(ledger_source).resolve()
            ledger_data = ledger_path.read_bytes()
            ledger = json.loads(ledger_data.decode("utf-8-sig"))
            ledger_sha = hashlib.sha256(ledger_data).hexdigest()
            ledger_files.checked[ledger_path] = ledger_sha
            if job is not None and ledger_sha != job.inputs["ledger"]["sha256"]:
                raise ValueError("Ledger has drifted from approved job")
            if ledger.get("model_sha256") != scene.sha or ledger.get("schema") != "dcc-ledger/1":
                raise ValueError("Stale ledger")
            if plan_path is not None and (Path(ledger["batch"]).resolve() != plan_path or
                                          ledger["batch_sha256"] != audit.files.checked[plan_path]):
                raise ValueError("Ledger is not bound to the current approved change plan")
            batch_file = ledger_files.check({"path": ledger["batch"], "sha256": ledger["batch_sha256"]})
            receipt_file = ledger_files.check({"path": ledger["receipt"], "sha256": ledger["receipt_sha256"]})
            rebuilt = reconcile(scene, batch_file, receipt_file, bound_plan=plan_path is not None)
            if rebuilt != ledger:
                raise ValueError("Recomputed reconciliation disagrees with existing ledger")
            report["ledger"] = {"counts": rebuilt["counts"], "unauthorized": rebuilt["unauthorized"],
                                "sha256": ledger_sha}
            for key in ("identity_moves", "sidecar_changes"):
                if key in rebuilt:
                    report["ledger"][key] = rebuilt[key]
            if rebuilt["counts"]["unfinished"] or rebuilt["unauthorized"]:
                raise ValueError("Unfinished planned actions or unauthorized edits remain")
            if plan is not None:
                check_plan_organization(plan, audit.doc.get("organization"), rebuilt)
        elif plan_path is not None or (audit is not None and audit.doc.get("batch_required")):
            raise ValueError("Current round includes changes but lacks a fixed-batch reconciliation ledger")
        final_images = None
        if args.stage == "deliver":
            final_images = collections.defaultdict(set)
            for source in report["visual"].get("view_sources", []):
                if source["full"]:
                    final_images[source["view_id"]].add(source["source"]["sha256"])
        required_views = ([args.view] if args.stage == "render" else list(job.views)) if job else None
        attach_commercial(report, scene, audit, args.stage, getattr(args, "commercial", None),
                          args.view, bool(job), final_images, required_views, getattr(args, "require_commercial", False))
        report["counts"] = dict(collections.Counter(row["status"] for row in report["checks"].values()))
        previous = resolve_previous(audit, args.previous_check)
        prior_file=Path(args.out)/"model-check.json"
        if job is None and not previous and prior_file.exists() and read(prior_file).get("issues"):previous=prior_file
        issues(report,previous,args.stage=="deliver")
        if digest(scene.model) != scene.sha or digest(scene.path) != report["scene_sha256"]:
            raise ValueError("Source model or scene dump modified during inspection")
        if audit is not None and digest(audit.path) != audit.sha:
            raise ValueError("Audit modified during preflight")
        checked_files = [scene.files, ledger_files]
        if audit is not None:
            checked_files.append(audit.files)
        for files in checked_files:
            if any(digest(path) != sha for path, sha in files.checked.items()):
                raise ValueError("Bound evidence modified during preflight")
        if job is not None and not report["blockers"]:
            job.check_inputs()
            _check_seam_job(report, job, args.view)
            if args.stage == "render":
                unique = {path: sha for files in checked_files for path, sha in files.checked.items()}
                evidence = [{"path": str(path), "sha256": sha} for path, sha in sorted(unique.items(), key=lambda item: str(item[0]))]
                report["render_approval"] = job.approve(args.view, args.out, report, evidence)
            else:
                report["delivered_views"] = job.delivery(report["visual"])
    except (ValueError, KeyError, TypeError, OSError, IndexError, OverflowError, RecursionError) as exc:
        if report is None:report={"schema":"dcc-model-check/1","checks":{},"blockers":[]}
        report["blockers"].append({"rule":"gate","priority":"P0","reason":str(exc)})
    report["allowed"]=not report["blockers"];publish(report,args.out)
    if not report["allowed"]:return 2
    if args.command:
        command=args.command[1:] if args.command[0]=="--" else args.command
        if not command:raise ValueError("Missing background render command")
        return subprocess.run(command,shell=False,stdin=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).returncode
    return 0

def main(argv=None):
    p=argparse.ArgumentParser(description="Cross-host native preflight and render gate")
    fs=p.add_subparsers(dest="op",required=True)
    def sub(name,flags):
        s=fs.add_parser(name);s.add_argument("--scene",required=name != "gate");s.add_argument("--out",required=True)
        for f,kw in flags:s.add_argument("--"+f,**kw)
        return s
    sub("scan",[("audit",{}),("commercial",{}),("require-commercial",dict(action="store_true")),
                ("previous-check",{}),("require-organization",dict(action="store_true"))])
    sub("impact", [("target", dict(action="append", required=True)), ("relations", {}), ("proposed", {}),
                   ("audit", {}), ("seam", dict(action="append", nargs=2, metavar=("UID", "SUB_ID")))])
    sub("plan",[("impact",dict(required=True)),("actions",dict(required=True)),("previous",{})])
    sub("reconcile",[("batch",dict(required=True)),("receipt",dict(required=True))])
    gt=sub("gate",[("job",{}),("view",{}),("audit",{}),("commercial",{}),("visual",{}),("ledger",{}),("image",{}),("previous-check",{}),
                   ("stage",dict(choices=["render","deliver"],required=True)),("require-commercial",dict(action="store_true")),
                   ("require-organization",dict(action="store_true"))]);gt.add_argument("command",nargs=argparse.REMAINDER)
    a=p.parse_args(argv)
    try:
        if a.op=="gate":return gate(a)
        s=Scene(a.scene)
        if a.op=="scan":
            r=scan(s,a.audit,a.require_organization,a.previous_check,a.commercial,a.require_commercial)
            publish(r,a.out);print(json.dumps(r["counts"],ensure_ascii=False));return 0 if r["allowed"] else 2
        if a.op == "impact":
            audit, _, _ = resolve_audit(s, a.audit) if a.audit or a.seam else (None, None, None)
            r = impact(s, a.target, a.relations, a.proposed, audit=audit, seams=a.seam)
        elif a.op=="plan":r=make_plan(s,a.impact,a.actions,a.previous)
        else:r=reconcile(s,a.batch,a.receipt)
        write(a.out,r)
        return int(a.op=="reconcile" and bool(r["counts"]["unfinished"] or r["unauthorized"]))*2
    except (ValueError,TypeError,KeyError,OSError,IndexError) as exc:
        if a.op=="scan":publish({"schema":"dcc-model-check/1","checks":{},"allowed":False,"blockers":[{"rule":"gate","priority":"P0","reason":str(exc)}]},a.out)
        print(str(exc),file=sys.stderr);return 2

if __name__=="__main__":sys.exit(main())
