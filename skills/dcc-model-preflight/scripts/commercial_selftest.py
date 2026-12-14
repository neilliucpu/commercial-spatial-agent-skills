"""Commercial gate regression cases; result JSON uses the historical selftest summary shape."""
import contextlib
import io
import json
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import traceback

from commercial_checks import evaluate, main as commercial_main
from evidence import Files, Scene, digest, read, write
from preflight import main as preflight_main
from selftest import fixture


def ref(path):
    return {"path": str(path.resolve()), "sha256": digest(path)}


class Case:
    def __init__(self, root):
        self.scene_path, self.audit_path, self.visual = fixture(root / "scene")
        self.scene = Scene(self.scene_path)
        self.model = self.scene.model
        self.root = root
        self.contract = root / "commercial.json"
        self.receipts = root / "reads.json"
        self.proof = root / "readings.json"
        self.approval = root / "approved.txt"
        self.approval.write_text("frozen user scope for synthetic tests", encoding="utf-8")
        self.bid = "AST_TBL_SAL_01"
        self.alias = self.bid + "__Proxy"
        self.view = "CAM_A"
        self.obj = {"business_id": self.bid, "category": "DSP", "native_id": "shelf", "tier": "Hero",
                    "reference_mode": "match_ref", "views": [self.view], "required_asset": True, "aliases": [self.alias]}
        self.doc = {"schema":"dcc-commercial/1", "model_sha256":self.scene.sha, "approval": ref(self.approval),
                    "views":[self.view], "lighting_views":[self.view], "objects":[self.obj], "producer_ids":["author"],
                    "questions":[], "receipts":{s: self.receipts.name for s in ("diagnostic", "render", "deliver")}}
        self.answers = {"schema":"dcc-commercial-observations/1", "model_sha256":self.scene.sha, "rows":[]}
        self.by_q, self.by_a, self.values = {}, {}, {}
        for rule, field, kind, expected in [
                ("asset","asset_status","enum","READY"), ("asset","file_safety","enum","cleared"),
                ("asset","license_status","enum","cleared"), ("RF-1","front_modules","integer",4),
                ("RF-2","relief_present","boolean",True), ("RF-3","wood_family","enum","walnut"),
                ("RF-4","product_posture","enum","upright"), ("LT-lite","visible_core_ids","id_set",["T1","T2"]),
                ("LT-lite","window_frame_readable","boolean",True), ("LT-lite","day_patch_hard_clipped","boolean",False),
                ("LT-A","effective_target_light","boolean",True), ("LT-B","target_lit","boolean",True)]:
            self.add(rule, field, kind, expected)
        self.refresh()

    def add(self, rule, field, kind, value):
        q = {"id":field, "rule":rule, "business_id":self.bid, "view_id":self.view, "field":field,
             "type":kind, "expected":value, "required":True, "stages":["diagnostic","render","deliver"]}
        a = {"question_id":field, "business_id":self.bid, "view_id":self.view, "stage":"diagnostic",
             "method":"native", "observer":"reader", "observed":value, "pointer":"/fields/"+field}
        self.doc["questions"].append(q)
        self.answers["rows"].append(a)
        self.by_q[field], self.by_a[field], self.values[field] = q, a, value

    def refresh(self):
        write(self.proof, {"model_sha256": self.scene.sha, "fields": self.values})
        for q in self.doc["questions"]:
            q["dependencies"] = {"design":ref(self.approval), "native":ref(self.proof)}
            a = self.by_a[q["id"]]
            a["evidence"] = ref(self.proof)
            a["dependency_sha256"] = {k:v["sha256"] for k,v in q["dependencies"].items()}

    def set(self, field, value):
        self.values[field] = value
        self.by_a[field]["observed"] = value
        self.refresh()

    def save(self):
        write(self.contract, self.doc)
        write(self.receipts, self.answers)

    def check(self, stage="diagnostic", **kw):
        self.save()
        return evaluate(self.contract, self.model, stage, **kw)[0]

    @staticmethod
    def row(report, qid):
        return next(r for r in report["rows"] if r["question_id"] == qid)

    def stage(self, stage):
        for a in self.answers["rows"]:
            a["stage"] = stage


def run():
    passed, failed = [], []
    def verify(name, test):
        try:
            with tempfile.TemporaryDirectory(prefix="dcc-commercial-") as tmp:
                c = Case(Path(tmp))
                if not test(c):
                    raise AssertionError("unexpected field decision")
            passed.append(name)
        except Exception as exc:
            failed.append({"case":name,"reason":str(exc),"traceback":traceback.format_exc()})
    def verdict(c, key, value, expected):
        c.set(key, value)
        r = c.check()
        return c.row(r, key)["result"] == expected and r["allowed"] == (expected == "PASS")
    def missing(c, key):
        c.answers["rows"].remove(c.by_a[key])
        r = c.check()
        return c.row(r, key)["result"] == "UNCHECKED" and not r["allowed"]
    def mutate(c, key, attr, value, status="UNCHECKED"):
        c.by_a[key][attr] = value
        r = c.check()
        return c.row(r, key)["result"] == status and not r["allowed"]
    verify("legacy_TBL_permanent_ID_DSP_category_and_proxy_alias",lambda c:
           c.check()["identity_index"][c.alias] == c.bid and c.check()["object_categories"][c.bid] == "DSP")
    verify("independent_positive_and_reference_order",lambda c:c.check()["allowed"] and c.check()["result"]=="PASS")
    for key, value in [("front_modules",1),("relief_present",False),("wood_family","coldgray"),
                      ("product_posture","flat"),("asset_status","MISSING"),("asset_status","PLACEHOLDER"),
                      ("file_safety","quarantined"),("license_status","review_required"),
                      ("visible_core_ids",["T2","T3"]),("effective_target_light",False),
                      ("target_lit",False),("window_frame_readable",False),("day_patch_hard_clipped",True)]:
        verify(key+"_"+str(value), lambda c,k=key,v=value:verdict(c,k,v,"FAIL"))
    verify("ID_set_not_order_sensitive", lambda c:verdict(c,"visible_core_ids",["T2","T1"],"PASS"))
    verify("unknown_does_not_become_zero",lambda c:verdict(c,"front_modules",None,"UNCHECKED"))
    verify("boolean_is_not_a_count",lambda c:verdict(c,"front_modules",True,"UNCHECKED"))
    verify("missing_hero_reading_is_unchecked",lambda c:missing(c,"asset_status"))
    verify("scope_missing_reference_answer",lambda c:missing(c,"wood_family"))
    verify("wrong_view",lambda c:mutate(c,"target_lit","view_id","CAM_B"))
    verify("wrong_stage",lambda c:mutate(c,"target_lit","stage","deliver"))
    verify("stale_dependency",lambda c:mutate(c,"target_lit","dependency_sha256",{}))
    verify("native_pointer_is_reread",lambda c:mutate(c,"front_modules","observed",1))
    verify("missing_evidence",lambda c:mutate(c,"front_modules","evidence",{"path":"missing","sha256":"0"*64}))
    def field_mutation(c, field, key, value):
        c.by_q[field][key]=value
        return c.check()
    verify("unsupported_native_geometry_from_screenshot",lambda c:
           c.row(field_mutation(c,"relief_present","requires_geometry",True),"relief_present")["result"]=="UNCHECKED")
    def optional(c):
        c.add("RF-3","delta_e00","number",3.0)
        c.set("delta_e00",200.0)
        r=c.check()
        return r["allowed"] and c.row(r,"delta_e00")["result"]=="UNCHECKED" and c.row(r,"delta_e00")["observed"]==200
    verify("uncalibrated_metric_observed_only",optional)
    def threshold_disguise(c):
        c.add("RF-3","iou_good","boolean",True)
        c.set("iou_good",False)
        return not c.row(c.check(),"iou_good")["action_blocked"]
    verify("boolean_on_pilot_metric_is_nonbinding",threshold_disguise)
    def not_applicable(c):
        c.by_q["visible_core_ids"].update(applicable=False, applicability_reason="approved rear-facing view")
        c.answers["rows"].remove(c.by_a["visible_core_ids"])
        r=c.check()
        return r["allowed"] and not c.row(r,"visible_core_ids")["applicable"]
    verify("rear_facing_lamp_not_zero_visible",not_applicable)
    def safety_na(c):
        c.by_q["file_safety"].update(applicable=False,applicability_reason="skip for pilot")
        return c.row(c.check(),"file_safety")["action_blocked"]
    verify("mandatory_asset_cannot_skip_file_safety",safety_na)
    def optical(c):
        c.add("LT-A","fixture_role","enum","shell_only")
        c.add("LT-A","light_source_role","enum","independent_presentation_light")
        c.refresh()
        return c.check()["allowed"]
    verify("pure_shell_and_separate_effect_light",optical)
    def positive_windows(c):
        c.by_q["window_frame_readable"]["expected"]=True
        c.add("LT-B","fridge_front_luminous","boolean",True)
        c.add("LT-B","wall_logo_backlit","boolean",True)
        c.add("LT-B","window_exterior_high_key","boolean",True)
        c.refresh()
        return c.check()["result"]=="PASS"
    verify("bright_window_and_two_distinct_sign_roles",positive_windows)
    def missing_plan(c):
        c.doc["questions"].remove(c.by_q["visible_core_ids"])
        c.answers["rows"].remove(c.by_a["visible_core_ids"])
        return any(i.endswith("/LT-lite/visible_core_ids") for i in c.check()["blocking_ids"])
    verify("missing_required_LT_question_cannot_pass",missing_plan)
    def collisions(c):
        c.doc["objects"].append({**c.obj,"business_id":"AST_DSP_SAL_02","native_id":"shelf2"})
        return "collision" in c.check()["error"]
    verify("alias_collision_rejected_without_renaming",collisions)
    def tier(c):
        c.obj["tiers_by_view"] = {c.view:"Mid"}
        c.doc["questions"]=[q for q in c.doc["questions"] if q["rule"] not in ("RF-2","RF-4")]
        ids={q["id"] for q in c.doc["questions"]}
        c.answers["rows"]=[a for a in c.answers["rows"] if a["question_id"] in ids]
        return c.check()["allowed"]
    verify("Mid_requires_RF1_RF3",tier)
    def hidden(c):
        c.scene.objects["shelf"]["visible"]=False
        r=c.check(scene=c.scene)
        return c.row(r,"asset_status")["result"]=="FAIL" and not r["allowed"]
    verify("native_hidden_Hero",hidden)
    def no_node(c):
        c.obj["native_id"]="deleted"
        return c.row(c.check(scene=c.scene),"asset_status")["result"]=="FAIL"
    verify("native_deleted_Hero",no_node)
    def stale_model(c):
        c.answers["model_sha256"]="f"*64
        return not c.check()["allowed"] and c.row(c.check(),"front_modules")["result"]=="UNCHECKED"
    verify("stale_model_receipt",stale_model)
    def local_invalidation(c):
        c.by_q["wood_family"]["dependencies"]["surfacing"] = ref(c.approval)
        r=c.check()
        return r["blocking_ids"]==["wood_family"] and c.row(r,"front_modules")["result"]=="PASS"
    verify("only_affected_dependency_invalidates",local_invalidation)
    def waiver_case(c, field="target_lit", expires=False, wrong=False, fail=False):
        q, a=c.by_q[field],c.by_a[field]
        q.update(waivable=True,use="L2",authorized_signer="lead")
        if fail:
            c.set(field,False)
        else:
            a["observed"]=None
        today=date.today()
        bound={"question_id":field,"business_id":c.bid,"view_id":c.view,"stage":"diagnostic","model_sha256":c.scene.sha,
               "signed_by":"other" if wrong else "lead","allowed_use":"L2 review","remaining_risk":"partial view",
               "unknown_reason":"occlusion","retest_owner":"reviewer","signed_on":str(today-timedelta(days=5)),
               "retest_due":str(today-timedelta(days=2)) if expires else str(today+timedelta(days=1)),
               "expires_on":str(today-timedelta(days=1)) if expires else str(today+timedelta(days=2)),
               "signature_evidence":ref(c.approval),"compensating_evidence":ref(c.proof)}
        wf=c.root/"authorization.json"
        write(wf,bound)
        a["waiver"]=ref(wf)
        r=c.check()
        if expires or wrong or field=="license_status" or fail:
            return not r["allowed"] and bool(c.row(r,field).get("waiver_rejected"))
        return r["allowed"] and r["result"]=="UNCHECKED" and c.row(r,field)["disposition"]=="conditionally_authorized"
    verify("waived_unknown_is_still_unknown",waiver_case)
    verify("expired_waiver",lambda c:waiver_case(c,expires=True))
    verify("wrong_signer",lambda c:waiver_case(c,wrong=True))
    verify("license_cannot_be_waived",lambda c:waiver_case(c,field="license_status"))
    verify("known_failure_cannot_be_waived",lambda c:waiver_case(c,fail=True))
    def self_grade(c):
        c.by_a["wood_family"].update(method="manual",observer="author",location="target face")
        return not c.check()["allowed"]
    verify("producer_cannot_blind_grade",self_grade)
    def outputs(c):
        c.stage("deliver")
        r=c.check(stage="deliver",final_images={c.view:{"f"*64}})
        return c.row(r,"target_lit")["action_blocked"] and not c.row(r,"front_modules")["action_blocked"]
    verify("preset_or_other_pixels_cannot_prove_delivered_view",outputs)
    def stage_binding(c):
        c.stage("render")
        c.by_q["target_lit"]["stages"]=["deliver"]
        # A diagnostic LT-B for render, distinct from the final file requirement.
        c.add("LT-B","pilot_target_visible","boolean",True)
        c.refresh()
        c.stage("render")
        return c.check(stage="render")["allowed"]
    verify("render_does_not_require_future_deliver_file",stage_binding)
    def job_view(c):
        return not c.check(required_views={"CAM_B"})["allowed"]
    verify("formal_job_views_cannot_be_omitted",job_view)
    def integration(c):
        c.save()
        check_folder=c.root/"scan"
        args=["scan","--scene",str(c.scene_path),"--audit",str(c.audit_path),"--commercial",str(c.contract),"--out",str(check_folder)]
        if preflight_main(args)!=0 or read(check_folder/"model-check.json")["commercial"]["result"]!="PASS":return False
        c.set("front_modules",1);c.save()
        if preflight_main(args)!=2:return False
        return any(r["rule"]=="commercial" for r in read(check_folder/"model-check.json")["blockers"])
    verify("normal_scan_pass_then_wrong_gondola_fails",integration)
    def normal_gate(c):
        c.set("front_modules",1);c.stage("render");c.save()
        audit=read(c.audit_path);audit["commercial"]=ref(c.contract);write(c.audit_path,audit)
        out=c.root/"gate"
        args=["gate","--stage","render","--scene",str(c.scene_path),"--audit",str(c.audit_path),"--out",str(out)]
        return preflight_main(args)==2 and read(out/"model-check.json")["commercial"]["result"]=="FAIL"
    verify("normal_gate_reaches_audit_pinned_scope_without_CLI",normal_gate)
    def command(c):
        c.save()
        output=c.root/"receipt.json"
        code=commercial_main(["--model",str(c.model),"--contract",str(c.contract),"--out",str(output)])
        return code==0 and read(output)["scope"]=="evidence_review_only"
    verify("diagnostic_CLI_never_issues_formal_render_permission",command)

    def geometry(c, rule, field, reading, geometry, expect, section=None):
        c.add(rule,field,"number",None)
        c.by_q[field]["geometry"] = geometry
        c.set(field,reading)
        q,a=c.by_q[field],c.by_a[field]
        if geometry.get("approved_range") is not None:
            q["dependencies"]["allowance"]=ref(c.approval)
        if section is not None:
            section_file=c.root/"section.json"
            write(section_file,{"thickness":section})
            q["dependencies"]["section"]=ref(section_file)
        a["dependency_sha256"]={k:v["sha256"] for k,v in q["dependencies"].items()}
        return c.row(c.check(),field)["result"]==expect
    for relation,field,reading,expected in [
            ("support","gap_mm",1.75,"PASS"),("support","gap_mm",2.5,"FAIL"),
            ("clash","penetration_mm",2.75,"PASS"),("clash","penetration_mm",4.0,"FAIL"),
            ("design_gap","gap_mm",4.0,"UNCHECKED"),("allowed_embed","penetration_mm",6.0,"UNCHECKED"),
            ("allowed_embed","gap_mm",1.0,"UNCHECKED")]:
        verify("R3_"+relation+"_"+str(reading)+"_"+field,lambda c,r=relation,f=field,v=reading,e=expected:
               geometry(c,"R3",f,v,{"profile":"L2","unit":"mm","relation":r},e))
    verify("approved_design_gap_4mm",lambda c:geometry(c,"R3","gap_mm",4.0,
           {"profile":"L2","unit":"mm","relation":"design_gap","approved_range":[3.7,4.3]},"PASS"))
    verify("allowed_embed_approved_6mm",lambda c:geometry(c,"R3","penetration_mm",6.0,
           {"profile":"L2","unit":"mm","relation":"allowed_embed","approved_range":[5.5,6.1]},"PASS"))
    verify("no_L2_tolerance_for_L3_order",lambda c:geometry(c,"R3","gap_mm",1,
           {"profile":"L3","unit":"mm","relation":"support"},"UNCHECKED"))
    for thickness, radius, expected in [(3,1,"PASS"),(3,1.1,"FAIL"),(6,2,"PASS"),(6,2.5,"FAIL"),(18,3,"PASS"),(None,1,"UNCHECKED")]:
        verify("thin_section_"+str(thickness)+"_"+str(radius),lambda c,t=thickness,r=radius,e=expected:
               geometry(c,"R2","edge_radius_mm",r,{"profile":"L2","unit":"mm","edge":"visible_solid",
                                                    "thickness_pointer":"/thickness"},e,t))
    verify("approved_square_edge",lambda c:geometry(c,"R2","edge_radius_mm",0,
           {"profile":"L2","unit":"mm","approved_range":[0,0]},"PASS"))
    verify("R4_measured_verticals",lambda c:geometry(c,"R4","vertical_deviation_deg",1.3,
           {"profile":"L2","unit":"deg","verticals_required":True},"FAIL"))
    def proxy(c):
        c.obj["representation"]="proxy"
        c.add("R1","proxy_bound","boolean",True)
        c.refresh()
        q=c.by_q["proxy_bound"]
        q["dependencies"].update(proxy=ref(c.model),binding=ref(c.proof))
        c.by_a["proxy_bound"]["dependency_sha256"]={k:v["sha256"] for k,v in q["dependencies"].items()}
        c.stage("render")
        render=c.check(stage="render")
        c.stage("deliver")
        deliver=c.check(stage="deliver")
        return render["allowed"] and any(x.endswith("/R1/proxy_hero_crop") for x in deliver["blocking_ids"])
    verify("Hero_proxy_early_dependency_late_image",proxy)
    def demanded(c):
        out=c.root/"no-contract"
        args=["scan","--require-commercial","--scene",str(c.scene_path),"--audit",str(c.audit_path),"--out",str(out)]
        return preflight_main(args)==2 and any(b["rule"]=="commercial" for b in read(out/"model-check.json")["blockers"])
    verify("requested_commercial_contract_missing_fails_closed",demanded)

    def excluded(c, field, *, tier="Hero", signed=None, stage="diagnostic"):
        c.obj["tier"] = tier
        q=c.by_q[field]
        q.update(applicable=False, applicability_reason="signed project card: local field outside this frame")
        if signed is not None:
            q["scope_exclusion"] = {"scope":"entire_view_rule" if q["rule"].startswith("LT-") else "entire_rule",
                                    "business_id":c.bid, "view_id":c.view, "rule":q["rule"],
                                    "stages":["diagnostic"], "approval_id":"REV-21",
                                    "signed_by":"project lead", "revision":"v1", "reason":"only the approved subset is in scope",
                                    "source":ref(c.approval), **signed}
        c.stage(stage)
        return c.check(stage=stage)
    for tier, field, rule in [
            ("Hero","front_modules","RF-1"),("Mid","front_modules","RF-1"),
            ("Hero","relief_present","RF-2"),("Mid","wood_family","RF-3"),
            ("Hero","effective_target_light","LT-A"),("Hero","target_lit","LT-B")]:
        def missing_active(c, tier=tier, field=field, rule=rule):
            r=excluded(c,field,tier=tier)
            return (not r["allowed"] and r["result"]=="UNCHECKED" and
                    any(k.endswith("/"+rule+"/coverage") for k in r["blocking_ids"]))
        verify("field_NA_cannot_cover_entire_"+tier+"_"+rule,missing_active)
    def local_only(c):
        c.add("RF-1","other_visible_module","integer",4)
        c.refresh()
        r=excluded(c,"front_modules")
        return r["allowed"] and c.row(r,"other_visible_module")["result"]=="PASS"
    verify("one_RF1_field_NA_other_independent_field_remains_active",local_only)
    def pass_exclusion(c, field):
        r=excluded(c,field,signed={})
        return r["allowed"] and c.row(r,field)["scope_exclusion_verified"] and not c.row(r,field)["applicable"]
    verify("signed_whole_object_rule_exclusion",lambda c:pass_exclusion(c,"front_modules"))
    verify("signed_whole_view_lighting_rule_exclusion",lambda c:pass_exclusion(c,"target_lit"))
    for name, invalid in [("wrong_view",{"view_id":"CAM_B"}),("wrong_stage",{"stages":["deliver"]}),
                          ("missing_signer",{"signed_by":""}),("stale_source",{"source":{"path":"approved.txt","sha256":"a"*64}})]:
        verify("scope_exclusion_"+name, lambda c,v=invalid:not excluded(c,"front_modules",signed=v)["allowed"])
    verify("light_object_exclusion_cannot_excuse_entire_view",lambda c:
           not excluded(c,"effective_target_light",signed={"scope":"entire_rule"})["allowed"])
    verify("approved_empty_display_no_RF4_merchandising_obligation",lambda c:
           excluded(c,"product_posture")["allowed"])
    verify("approved_absent_window_frame",lambda c:excluded(c,"window_frame_readable")["allowed"])
    def proxy_na(c):
        c.obj["representation"]="proxy"
        c.add("R1","proxy_bound","boolean",True)
        c.refresh()
        r=excluded(c,"proxy_bound",signed={})
        return not r["allowed"] and any(k.endswith("/R1/proxy_bound") for k in r["blocking_ids"])
    verify("Hero_proxy_bound_cannot_be_marked_out_of_scope",proxy_na)
    return passed,failed


if __name__=="__main__":
    with contextlib.redirect_stdout(io.StringIO()):
        passed,failed=run()
    print(json.dumps({"passed":len(passed), "failed":len(failed), "cases":passed, "failures":failed},ensure_ascii=False))
    sys.exit(bool(failed))
