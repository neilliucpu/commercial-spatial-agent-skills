"""Synthetic geometry regression suite. Distinct from the native host smoke tests."""
import argparse
import os
import runpy
import json
import struct
import sys
import tempfile
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from PIL import Image
from evidence import Scene, digest, read, write, PASS, FAIL, UNKNOWN
from workflow import changed, impact, make_plan, reconcile
from geometry_checks import measure_probe
from preflight import scan, main

I=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
def ref(path,**more):return dict(path=str(path.resolve()),sha256=digest(path),**more)
def cube(path):
    vs=[(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1)]
    faces=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(3,7,6,2),(0,4,7,3),(1,2,6,5)]
    with path.open("w",encoding="utf8") as out:
        for i,(a,b,c,d) in enumerate(faces):
            for t in [(a,b,c),(a,c,d)]:out.write(json.dumps({"face":i,"xyz":[vs[j] for j in t]})+"\n")

def fixture(root,z=10,bad=False):
    root.mkdir();model=root/"model.fixture";model.write_text(str((z,bad)),encoding="ascii")
    surf=root/"triangles.jsonl";cube(surf)
    def ob(uid,role,bb,mat="paint"):
        a,b=bb;t=I.copy()
        for k in range(3):t[k*4+k]=b[k]-a[k];t[k*4+3]=a[k]
        return dict(id=uid,name=uid,role=role,visible=True,mesh="box",world=t,bounds_mm=bb,parent=None,materials=[mat])
    objs=[ob("shelf","cabinet",[[0,0,0],[100,100,10]]),ob("book","product",[[20,20,z],[35,35,z+18]]),
        ob("shelf2","shelf",[[0,0,40],[100,100,50]]),ob("wall1","wall",[[120,0,0],[130,100,100]]),
        ob("wall2","wall",[[120,100,0],[130,200,100]],"gray" if bad else "paint"),ob("tray","cable_tray",[[0,220,105],[100,228,109]]),
        ob("fixture","light_fixture",[[0,220,100],[100,228,105]]),ob("spare","decor",[[210,0,10],[220,10,20]])]
    for o in objs:
        if o["id"]=="book":o["rest_on"]="shelf"
        if o["id"]=="tray":o["host"]="deleted_lamp" if bad else "fixture"
        if o["id"]=="fixture":o["assembly_id"]="L1"
    mats=[dict(id="paint",name="Paint",placeholder=False,textures=[]),dict(id="gray",name="Default",placeholder=True,textures=[])]
    n=len(objs)
    data={"schema":"dcc-model-preflight/1","units":"mm","host":"geometry-fixture","model":ref(model),"objects":objs,"materials":mats,
          "lights":[] if bad else [{"id":"strip","enabled":True,"emissive":True,"host":"shelf2","world_endpoints_mm":[[0,2,60],[100,2,60]],"direction_world":[0,0,-1]}],"meshes":{"box":dict(ref(surf),format="jsonl-triangles-v1")},
          "coverage":dict(native_objects=n,exported_objects=n,native_visible_objects=n,exported_visible_objects=n,native_unique_faces=6,
                          native_visible_face_occurrences=n*6,exported_visible_face_occurrences=n*6,unrepresented_ids=[])}
    dpi=root/"scene-dump.json";write(dpi,data)
    proof=root/"measurements.json";write(proof,dict(model_sha256=digest(model),data={"unauthorized":0},selection={"count":8,"tested_count":8}))
    base={"schema":"dcc-model-audit/1","model_sha256":digest(model),"rules":{}}
    def rule(name,ids,**probe):
        item=dict(id=name,objects=ids,position_mm=[20,20,z],method="native fixture unit-box geometry, registered functional relations",source=ref(proof),probe=probe)
        base["rules"][name]=dict(applicability="fixture design schedule and current native inventory",scope=ids,scope_source=ref(proof),rows=[item])
    rule("support",["book","shelf"],kind="box_support",child="book",host="shelf")
    rule("clash",["book","shelf"],kind="box_pair")
    rule("finish",["wall1","wall2"],kind="material_bindings",expected_material="paint")
    rule("material",["wall1","wall2"],kind="material_bindings")
    rule("coplanar",["wall1","wall2"],kind="face_overlap",a="wall1",b="wall2",faces_a=["0"],faces_b=["0"])
    rule("duplicate",["book","spare"],kind="mesh_identity")
    rule("scale",["book"],kind="extent",axis="z",min_mm=17,max_mm=21)
    rule("direction",["book"],kind="vector",axis="y",expected=[0,1,0],limit_deg=1)
    rule("outside",[o["id"] for o in objs],kind="rectangular_envelope",bounds_mm=[[-5,-5,-5],[230,240,120]],confirmed_rectangular=True)
    rule("placement",["book","shelf"],kind="box_support",child="book",host="shelf")
    rule("orphans",["tray"],kind="required_hosts",allowed_host_roles=["light_fixture"])
    rule("shelf_light",["shelf2"],kind="shelf_receivers",levels=["shelf2"],span_axis="x",min_span_fraction=.99,min_downward_cos=.95,min_height_mm=5,max_height_mm=20)
    rule("scope_change",["book"],kind="baseline_diff",baseline=ref(dpi),allowed=[])
    payload=read(proof);payload["scopes"]={k:v["scope"] for k,v in base["rules"].items()};write(proof,payload)
    for k,v in base["rules"].items():
        v["scope_source"]=ref(proof,pointer="/scopes/"+k)
        v["rows"][0]["source"]=ref(proof)
    ap=root/"audit.json";write(ap,base)
    image=root/"review.png";Image.new("RGB",(48,48),(135,135,135)).save(image)
    vis=root/"visual.json";write(vis,dict(schema="dcc-visual/1",model_sha256=digest(model),reviewer="test human",method="fixture validation only",
        views=[dict(camera="fixture",image=ref(image),objects=["book"],observation="book at measured bearing",findings=[])]))
    return dpi,ap,vis

def organization_suite(root, scene_path, audit_path, verify):
    original_scene, original_audit = read(scene_path), read(audit_path)
    native = {
        "schema": "dcc-organization-native/1", "host": "su",
        "nodes": {
            "walls": {"kind": "group", "name": "Walls", "parent": None},
            "wall1": {"kind": "group", "name": "Wall 1", "parent": "walls", "definition": "wall"},
        },
        "raw_tag_violations": [],
        "contexts": {"Plan": {"tags": {"Walls": True}}},
    }
    original_audit["organization"] = {
        "host": "su",
        "nodes": {"walls": {"kind": "group", "unique_group": True}, "wall1": {"ancestor": "walls"}},
        "raw_scope_roots": [None],
        "visibility": [{"context": "Plan", "channel": "tags", "target": "Walls", "visible": True}],
    }
    audit = root / "audit-organization.json"
    write(audit, original_audit)
    sample = scene_path.parent / "organization-scene.json"
    marker = root / "organization.marker"
    command = ["--", sys.executable, "-c", "from pathlib import Path; Path(" + repr(str(marker)) + ").touch()"]
    gate = ["gate", "--stage", "render", "--require-organization", "--scene", str(sample), "--audit", str(audit)]

    def result(output):
        folder = root / output
        code = main(gate + ["--out", str(folder)] + command)
        return code, read(folder / "model-check.json")

    write(sample, dict(original_scene, organization=native))
    code, report = result("organization-valid")
    verify("SU organization positive sample passes and runs subcommand", code == 0 and marker.is_file()
           and report["checks"]["organization"]["status"] == PASS)
    marker.unlink()
    native["nodes"]["wall1"]["parent"] = None
    native["raw_tag_violations"].append(
        {"owner": "wall1", "path": "wall1/edge:74", "entity": "74", "tag": "Walls", "kind": "edge"})
    write(sample, dict(original_scene, organization=native))
    code, report = result("organization-invalid")
    blockers = report["blockers"]
    verify("Wrong parent group and wrong raw-edge Tag block precisely", code == 2 and not marker.exists()
           and {row["inspection_key"] for row in blockers} == {"ancestor", "raw_tags"}
           and any(row["actual"][0]["path"] == "wall1/edge:74" for row in blockers if row["inspection_key"] == "raw_tags"))
    native["nodes"]["wall1"]["parent"] = "walls"
    native["raw_tag_violations"].clear()
    write(sample, dict(original_scene, organization=native))
    code, report = result("organization-invalid")
    verify("Retested organization issue reuses MC ID and closes", code == 0 and marker.is_file() and report["verified_issues"] == 2)
    marker.unlink()
    write(sample, original_scene)
    code, report = result("organization-unchecked")
    verify("Missing organization native evidence blocks", code == 2 and not marker.exists()
           and report["checks"]["organization"]["status"] == UNKNOWN)
    code = main(["scan", "--require-organization", "--scene", str(scene_path), "--audit", str(audit_path),
                 "--out", str(root / "organization-required")])
    verify("Gate requiring organization rejects missing expectations", code == 2)


def suite(root):
    results=[]
    def check(name,condition):
        if not condition:raise AssertionError(name)
        results.append(name)
    before,ab,visb=fixture(root/"a",16,True);after,aa,visa=fixture(root/"b",10,False)
    organization_suite(root, after, aa, check)
    s0,s1=Scene(before),Scene(after);bad=scan(s0,ab);ok=scan(s1,aa)
    check("True geometry detects six defects",all(bad["checks"][k]["status"]==FAIL for k in ("support","placement","finish","material","orphans","shelf_light")))
    check("Clean sample passes all 13 criteria",ok["allowed"] and all(v["status"]==PASS for v in ok["checks"].values()))
    buried,ax,_=fixture(root/"c",5,False);tx=scan(Scene(buried),ax)
    check("Shelf sunk 5mm clashes",all(tx["checks"][k]["status"]==FAIL for k in ("placement","clash")))
    token=root/"render.marker"
    suffix=["--",sys.executable,"-c","from pathlib import Path; Path("+repr(str(token))+").touch()"]
    check("Failing baseline scene blocks launch",main(["gate","--stage","render","--scene",str(before),"--audit",str(ab),"--visual",str(visb),"--out",str(root/"g0")]+suffix)==2 and not token.exists())
    check("First render requires no prior visual review",main(["gate","--stage","render","--scene",str(after),"--audit",str(aa),"--out",str(root/"g1")]+suffix)==0 and token.is_file())
    iv=impact(s0,["book"]);ip=root/"impact.json";write(ip,iv)
    iv2=impact(s0,["fixture"]);check("Reverse lookup finds cable tray",any(r["object"]=="tray" for r in iv2["objects"]))
    # Isolate ledger from the six simultaneous defects: float-only baseline and lowered current book.
    bk,ac,_=fixture(root/"d",16,False);s2=Scene(bk)
    iv=impact(s2,["book"]);write(ip,iv)
    origin=root/"actions.json"
    acts=[dict(id=u["object"],object=u["object"],action="reseat" if u["object"]=="book" else "keep",reason="registered support plane",
               expect={"bounds_mm":s1.objects["book"]["bounds_mm"]} if u["object"]=="book" else {},source=ref(ac)) for u in iv["objects"]]
    write(origin,{"actions":acts});bpath=root/"batch.json";batch=make_plan(s2,ip,origin);write(bpath,batch)
    receipt=root/"receipt.json";rec={"before_sha256":s2.sha,"model_sha256":s1.sha,"actions":[dict(id=a["id"],object=a["object"],applied=True,method="native readback") for a in acts]}
    write(receipt,rec);ledger=reconcile(s1,bpath,receipt)
    check("Native re-check required to close action",ledger["counts"]["unfinished"]==0 and ledger["unauthorized"]==[])
    write(receipt,dict(rec,actions=[]));ledger=reconcile(s1,bpath,receipt)
    check("Empty receipt cannot masquerade as applied edit",ledger["counts"]["verified"]==0 and ledger["counts"]["unfinished"]==len(acts))
    incomplete=read(aa);r=incomplete["rules"]["support"];r["rows"]=[];ta=root/"partial.json";write(ta,incomplete)
    check("Scope without measurement rows blocks",scan(s1,ta)["checks"]["support"]["status"]==UNKNOWN)
    forgery=read(aa);r=forgery["rules"]["support"]["rows"][0];r.pop("probe");r["metric"]={"gap_mm":0};write(ta,forgery)
    check("Untraceable hand-typed zero is rejected",scan(s1,ta)["checks"]["support"]["status"]==UNKNOWN)
    wr=read(visa);wr["views"][0]["findings"]=[dict(rule="support",description="book visibly floats",objects=["book"],position_mm=[1,1,1])]
    tv=root/"visualbad.json";write(tv,wr)
    check("Visual finding blocks independently",main(["gate","--stage","render","--scene",str(after),"--audit",str(aa),"--visual",str(tv),"--out",str(root/"gv")])==2)
    clean=read(visa);image=Path(clean["views"][0]["image"]["path"])
    full=root/"large.png";Image.new("RGB",(1800,1200),(135,135,135)).save(full)
    thumb=root/"thumb.jpg";Image.new("RGB",(1269,846),(135,135,135)).save(thumb)
    clean["views"][0]["image"]=ref(thumb);clean["views"][0]["source_image"]=ref(full);write(tv,clean)
    delivery=["gate","--stage","deliver","--scene",str(after),"--audit",str(aa),"--visual",str(tv),"--image",str(full),"--out",str(root/"gd")]
    check("Lightweight review passes with source hash and pixel parity",main(delivery)==0)
    Image.new("RGB",(1269,846),(3,24,241)).save(thumb);clean["views"][0]["image"]=ref(thumb);write(tv,clean)
    check("Swapped image blocked by pixel parity even with updated SHA",main(delivery)==2)
    missing=read(after);missing["objects"].pop();bp=root/"missing.json";write(bp,missing)
    def rejected(fn):
        try:fn()
        except (ValueError,KeyError,OSError):return True
        return False
    check("Deleted object caught by host coverage census",rejected(lambda:Scene(bp)))
    data=read(after);side=Path(data["meshes"]["box"]["path"]);lines=side.read_text("utf8").splitlines()
    corrupt=root/"missing-face.jsonl";write(corrupt,"\n".join(lines[:-2])+"\n");data["meshes"]["box"].update(ref(corrupt));write(bp,data)
    check("Deleted face rejected even with recomputed file hash",rejected(lambda:Scene(bp)))
    vv=read(aa);vv["rules"]["outside"]["scope"].pop();write(ta,vv)
    check("Silently shrinking scope rejected by screening source",scan(s1,ta)["checks"]["outside"]["status"]==UNKNOWN)
    vv=read(aa);vv["rules"]["direction"]["rows"][0]["probe"]["expected"]=[0,-1,0];write(ta,vv)
    check("Reversed furniture measures 180-degree deviation",scan(s1,ta)["checks"]["direction"]["status"]==FAIL)
    vv=read(aa);vv["rules"]["scale"]["rows"][0]["probe"]["min_mm"]=19;write(ta,vv)
    check("Actual scale below minimum fails",scan(s1,ta)["checks"]["scale"]["status"]==FAIL)
    vv=read(aa);vv["rules"]["outside"]["rows"][0]["probe"]["bounds_mm"]=[[0,0,0],[200,240,120]];write(ta,vv)
    check("Exterior vertex outside project boundary fails",scan(s1,ta)["checks"]["outside"]["status"]==FAIL)
    moved=read(after);bo=next(v for v in moved["objects"] if v["id"]=="book")
    sp=next(v for v in moved["objects"] if v["id"]=="spare")
    sp["bounds_mm"]=bo["bounds_mm"];sp["world"]=bo["world"];write(bp,moved);s3=Scene(bp)
    check("Coincident duplicate geometry detected from triangles",scan(s3,aa)["checks"]["duplicate"]["status"]==FAIL)
    vv=read(aa);row=vv["rules"]["coplanar"]["rows"][0];row["objects"]=["book","spare"];vv["rules"]["coplanar"]["scope"]=row["objects"]
    sx=root/"cap-scopes.json";write(sx,dict(model_sha256=s3.sha,scope=row["objects"]))
    vv["rules"]["coplanar"]["scope_source"]=ref(sx,pointer="/scope");row["probe"].update(a="book",b="spare");write(ta,vv)
    check("Non-zero coplanar triangle overlap fails",scan(s3,ta)["checks"]["coplanar"]["status"]==FAIL)
    write(receipt,rec);check("Unauthorized entity change blocks reconciliation",reconcile(s3,bpath,receipt)["unauthorized"]==["spare"])
    prev=root/"prev.json";write(prev,dict(schema="dcc-ledger/1",model_sha256=s2.sha,iteration=2,attempts={"older":2}))
    next_batch=make_plan(s2,ip,origin,prev)
    check("New issue proceeds in batch 3 while preserving prior counts",next_batch["iteration"]==3 and next_batch["attempts"]=={"older":2,"book":1})
    write(prev,dict(schema="dcc-ledger/1",model_sha256=s2.sha,iteration=2,attempts={"book":2}))
    check("P0 issue rejected after exhausting retry budget",rejected(lambda:make_plan(s2,ip,origin,prev)))
    write(prev,dict(schema="dcc-ledger/1",model_sha256=s2.sha,iteration=1,attempts={"book":1}))
    for a in acts:a["priority"]="P2"
    write(origin,{"actions":acts})
    check("P2 second repair attempt rejected",rejected(lambda:make_plan(s2,ip,origin,prev)))
    oldreview=read(visa);oldreview["views"][0]["findings"]=[dict(rule="direction",objects=["book"],description="visible grain",position_mm=[1,1,1])]
    original=root/"old-visual.json";write(original,oldreview)
    baseline=["gate","--stage","deliver","--scene",str(after),"--audit",str(aa),"--visual",str(original),"--image",str(image),"--out",str(root/"historical")]
    check("Visual finding generates deterministic MC ID",main(baseline)==2 and next(iter(read(root/"historical/model-check.json")["issues"])).startswith("MC-"))
    clean=read(visa);write(original,clean)
    check("Same old image cannot close visual finding",main(baseline)==2)
    s1.model.write_bytes(b"changed")
    check("Model SHA mismatch invalidates prior pass",main(["gate","--stage","render","--scene",str(after),"--audit",str(aa),"--visual",str(visa),"--out",str(root/"gs")])==2)
    return results

def su_face_fixture(root, mutation=None):
    root.mkdir()
    model = root / "panel.skp"
    model.write_text(mutation or "baseline", encoding="ascii")
    mesh = root / "panel.bin"
    face_map = root / "panel.materials.bin"
    uv = root / "panel.uv.jsonl"
    bindings = [(1, 2), (2, 1), (1, 2)]
    if mutation == "swap":
        bindings[1], bindings[2] = bindings[2], bindings[1]
    with mesh.open("wb") as geometry, face_map.open("wb") as materials, uv.open("w", encoding="utf8") as uv_rows:
        for index, (front, back) in enumerate(bindings):
            face_id = 101 + index
            x = 10 * index
            xyz = [[x, 0, 0], [x + 8, 0, 0], [x, 8, 0]]
            geometry.write(struct.pack("<qii9f", face_id, 1, 1, *(value for point in xyz for value in point)))
            materials.write(struct.pack("<qqqi", face_id, front, back, 1))
            if mutation == "missing-uv" and index == 1:
                continue
            if mutation == "invalid-uv" and index == 1:
                xyz[0] = [99, 0, 0]
            offset = 0.25 if mutation == "offset" and index == 1 else (
                1e-4 if mutation == "tiny-offset" and index == 1 else 0
            )
            front_uvq = [[offset, 0, 1], [1 + offset, 0, 1], [offset, 1, 1]]
            back_uvq = [[0, 0, 1], [1, 0, 1], [0, 1, 1]]
            if mutation == "ulp-drift" and index == 1:
                front_uvq[0][0] += 2.22e-15
                front_uvq[1][1] -= 1.11e-16
                back_uvq = [[-0.0, -0.0, 1], [1.0, -0.0, 1], [-0.0, 1.0, 1]]
            elif mutation == "q-scaled" and index == 1:
                front_uvq = [[u * 2.5, v * 2.5, q * 2.5] for u, v, q in front_uvq]
                back_uvq = [[u * -0.5, v * -0.5, q * -0.5] for u, v, q in back_uvq]
            elif mutation == "near-zero-q" and index == 1:
                front_uvq[0][2] = 1e-15
            uv_rows.write(json.dumps(dict(
                face=face_id, xyz=xyz, front_uvq=front_uvq, back_uvq=back_uvq,
            )) + "\n")
    texture = root / "grain.png"
    Image.new("RGB", (4, 4), (120, 80, 40)).save(texture)
    scene = root / "scene-dump.json"
    write(scene, {
        "schema": "dcc-model-preflight/1", "units": "mm", "host": "SketchUp 26.2.243", "model": ref(model),
        "objects": [dict(id="201", name="Frozen Panel", visible=True, parent=None, world=I, mesh="301",
                         definition="301", instance_material=None, materials=["1", "2"],
                         bounds_mm=[[0, 0, 0], [28, 8, 0]])],
        "materials": [dict(id=str(i), name="Finish " + str(i), textures=[ref(texture)]) for i in (1, 2)],
        "meshes": {"301": ref(mesh, format="skp-mesh-v1", faces=3, visible_faces=3,
                              material_pairs={"1/2": 2, "2/1": 1},
                              face_bindings=ref(face_map, format="little-endian int64 face/front/back persistent IDs (0 inherits); int32 visible"),
                              uv=ref(uv, format="jsonl-native-face-three-point-uvq"))},
        "coverage": dict(native_objects=1, exported_objects=1, native_visible_objects=1, exported_visible_objects=1,
                         native_unique_faces=3, native_visible_face_occurrences=3, exported_visible_face_occurrences=3,
                         unrepresented_ids=[]),
    })
    return Scene(scene)


def make_batch_fixture(root, before, after, target, action, expect, *, identity=None, result_object=None):
    scope = impact(before, [target])
    scope_path = root / "impact.json"
    write(scope_path, scope)
    source = root / "plan-source.json"
    write(source, {"model_sha256": before.sha})
    actions = [
        dict(id=row["object"], object=row["object"], action=action if row["object"] == target else "keep",
             reason="fixed plan on native evidence", source=ref(source),
             expect=expect if row["object"] == target else {})
        for row in scope["objects"]
    ]
    actions_path = root / "actions.json"
    dispositions = {"actions": actions, "model_sha256": before.sha}
    if identity is not None:
        dispositions["identity"] = identity
    write(actions_path, dispositions)
    batch_path = root / "batch.json"
    write(batch_path, make_plan(before, scope_path, actions_path))
    receipt_path = root / "receipt.json"
    applied = [dict(id=row["id"], object=row["object"], applied=True, method="native fixture readback")
               for row in actions]
    if result_object is not None:
        next(row for row in applied if row["object"] == target)["result_object"] = result_object
    write(receipt_path, {
        "before_sha256": before.sha, "model_sha256": after.sha,
        "batch_sha256": digest(batch_path), "actions": applied,
    })
    return batch_path, receipt_path


def su_face_regression(root, mutation):
    before = su_face_fixture(root / "before")
    after = su_face_fixture(root / "after", mutation)
    batch, receipt = make_batch_fixture(root, before, after, "201", "keep", {})
    ledger = reconcile(after, batch, receipt)
    difference = sorted(changed(before, after))
    scope = measure_probe("scope_change", dict(kind="baseline_diff", baseline=ref(before.path), allowed=[]),
                          after.objects, after)
    return (
        difference == ["201"] and scope == {"unauthorized": 1} and ledger["unauthorized"] == ["201"]
        and ledger["counts"]["kept_verified"] == 0,
        dict(changed=difference, scope_change=scope, unauthorized=ledger["unauthorized"],
             kept_verified=ledger["counts"]["kept_verified"]),
    )


def su_face_invariant_regression(root, mutation):
    before = su_face_fixture(root / "before")
    after = su_face_fixture(root / "after", mutation)
    batch, receipt = make_batch_fixture(root, before, after, "201", "keep", {})
    ledger = reconcile(after, batch, receipt)
    difference = sorted(changed(before, after))
    scope = measure_probe("scope_change", dict(kind="baseline_diff", baseline=ref(before.path), allowed=[]),
                          after.objects, after)
    sidecars = ledger.get("sidecar_changes")
    return (
        difference == [] and scope == {"unauthorized": 0} and ledger["unauthorized"] == []
        and ledger["counts"]["kept_verified"] == 1 and sidecars == {},
        dict(changed=difference, scope_change=scope, unauthorized=ledger["unauthorized"],
             kept_verified=ledger["counts"]["kept_verified"], sidecar_changes=sidecars),
    )


def su_legacy_profile_regression(root):
    before = su_face_fixture(root / "before")
    after = su_face_fixture(root / "after")
    batch, receipt = make_batch_fixture(root, before, after, "201", "keep", {})
    legacy = read(batch)
    legacy["fingerprint_profile"] = "su-face-evidence/1"
    write(batch, legacy)
    write(receipt, dict(read(receipt), batch_sha256=digest(batch)))
    try:
        reconcile(after, batch, receipt)
    except ValueError as error:
        return "Incompatible batch fingerprint profile" in str(error), {"rejected": str(error)}
    return False, {"rejected": None}


def su_invalid_uv_regression(root, mutation, expected_error):
    before = su_face_fixture(root / "before")
    after = su_face_fixture(root / "after", mutation)
    batch, receipt = make_batch_fixture(root, before, after, "201", "keep", {})
    probes = {
        "scope_change": lambda: measure_probe(
            "scope_change", dict(kind="baseline_diff", baseline=ref(before.path), allowed=[]), after.objects, after
        ),
        "ledger": lambda: reconcile(after, batch, receipt),
    }
    rejected = {}
    for label, execute in probes.items():
        try:
            execute()
        except ValueError as error:
            rejected[label] = str(error)
    return len(rejected) == len(probes) and all(expected_error in error for error in rejected.values()), rejected


def gate_regression(root, *, embedded=False, override=False, bound=False, organization=False, valid=False,
                    wrong_batch=False):
    scene_path, audit_path, _ = fixture(root / "current")
    audit = read(audit_path)
    flags = []
    if bound:
        if organization and valid:
            checked_scene = root / "organized-scene.json"
            native = {
                "schema": "dcc-organization-native/1", "host": "su",
                "nodes": {
                    "book": {"kind": "group", "name": "Book", "parent": None},
                    "shelf": {"kind": "group", "name": "Shelf", "parent": None},
                },
                "raw_tag_violations": [],
                "contexts": {},
            }
            write(checked_scene, dict(read(scene_path), organization=native))
            scene_path = checked_scene
            audit["organization"] = {"host": "su", "nodes": {"book": {"kind": "group", "parent": None}},
                                     "raw_scope_roots": [None]}
        if organization or (not valid and not wrong_batch):
            before_path, _, _ = fixture(root / "before")
            data = read(before_path)
            model = Path(data["model"]["path"])
            model.write_bytes(b"native model before reparent")
            data["model"] = ref(model)
            next(obj for obj in data["objects"] if obj["id"] == "book")["parent"] = "shelf"
            write(before_path, data)
            action, expect = "follow", {"parent": None}
        else:
            before_path, _, _ = fixture(root / "before", z=16)
            book = next(obj for obj in read(scene_path)["objects"] if obj["id"] == "book")
            action, expect = "reseat", {"bounds_mm": book["bounds_mm"]}
        before, after = Scene(before_path), Scene(scene_path)
        batch, receipt = make_batch_fixture(root, before, after, "book", action, expect)
        audit["change_plan"] = ref(batch)
        if organization or valid or wrong_batch:
            if wrong_batch:
                alternate = root / "other-batch.json"
                changed_batch = read(batch)
                changed_batch["attempts"]["alternate"] = 1
                write(alternate, changed_batch)
                write(receipt, dict(read(receipt), batch_sha256=digest(alternate)))
                try:
                    reconcile(after, batch, receipt, bound_plan=True)
                except ValueError as error:
                    if "approved batch SHA" not in str(error):
                        raise
                else:
                    return False, {"reconcile": "Native receipt accepted by alternate plan"}
                batch = alternate
            ledger = root / "ledger.json"
            write(ledger, reconcile(after, batch, receipt))
            flags += ["--ledger", str(ledger)]
    elif not valid:
        audit["batch_required"] = True
    pinned_audit = root / "bound-audit.json"
    write(pinned_audit, audit)
    if embedded:
        embedded_scene = root / "embedded-scene.json"
        write(embedded_scene, dict(read(scene_path), audit=ref(pinned_audit)))
        scene_path = embedded_scene
        if override:
            flags += ["--audit", str(audit_path)]
    else:
        flags += ["--audit", str(pinned_audit)]
    marker = root / "render.marker"
    output = root / "gate"
    command = ["--", sys.executable, "-B", "-c", "from pathlib import Path; Path(" + repr(str(marker)) + ").touch()"]
    args = ["gate", "--stage", "render", "--scene", str(scene_path), "--out", str(output)]
    code = main(args + flags + command)
    report = read(output / "model-check.json")
    blockers = report["blockers"]
    passed = code == 0 and marker.exists() and not blockers if valid else (
        code == 2 and bool(blockers) and not marker.exists()
    )
    if organization:
        check = report["checks"].get("organization", {})
        passed = passed and check.get("status") == (PASS if valid else UNKNOWN)
    if wrong_batch:
        passed = passed and any("Ledger is not bound to the current approved change plan" in row["reason"] for row in blockers)
    return passed, dict(exit_code=code, started=marker.exists(), blockers=[row["reason"] for row in blockers])


def identity_scene(root, parent, *, duplicate=False, legacy=False):
    original = su_face_fixture(root, "reparent" if parent == "202" else None)
    model = read(original.path)
    panel = model["objects"][0]
    panel.update(id=parent + "/501", parent=parent)
    groups = [
        dict(id=uid, name=name, world=I, visible=True, mesh=None, parent=None, materials=[])
        for uid, name in (("201", "Old Group"), ("202", "New Group"))
    ]
    nodes = {
        "201": dict(name="Old Group", kind="group", parent=None, uid="old-group", sub_id="root"),
        "202": dict(name="New Group", kind="group", parent=None, uid="new-group", sub_id="root"),
        panel["id"]: dict(name=panel["name"], kind="component", definition="301",
                          parent=parent, uid="panel", sub_id="finish"),
    }
    if legacy:
        panel_node = nodes[panel["id"]]
        panel_node.pop("uid")
        panel_node.pop("sub_id")
        panel_node["business_id"] = "old-panel"
    model["objects"] = [*groups, panel]
    if duplicate:
        other = dict(panel, id=parent + "/502")
        model["objects"].append(other)
        nodes[other["id"]] = dict(nodes[panel["id"]])
        for category in ("native_visible_face_occurrences", "exported_visible_face_occurrences"):
            model["coverage"][category] += 3
    count = len(model["objects"])
    for category in ("native_objects", "exported_objects", "native_visible_objects", "exported_visible_objects"):
        model["coverage"][category] = count
    model["organization"] = {"schema": "dcc-organization-native/1", "host": "su", "nodes": nodes,
                             "raw_tag_violations": [], "contexts": {}}
    write(original.path, model)
    return Scene(original.path)


def su_identity_regression(root, *, duplicate=False, legacy=False):
    before = identity_scene(root / "before", "201", legacy=legacy)
    after = identity_scene(root / "after", "202", duplicate=duplicate, legacy=legacy)
    identity = {"project_id": "fixture", "legacy": []}
    if legacy:
        registry = root / "legacy-registry.json"
        write(registry, {"schemaVersion": 1, "scenePath": str(before.model),
                         "records": [{"id": "rec-panel", "native": {"instancePath": "201/501"}}]})
        identity.update(registry=ref(registry), legacy=[
            dict(uid="panel", sub_id="finish", business_id="old-panel", record_id="rec-panel")
        ])
    batch, receipt = make_batch_fixture(root, before, after, "201/501", "follow", {"parent": "202"},
                                        identity=identity, result_object="202/501")
    try:
        result = reconcile(after, batch, receipt)
    except ValueError as error:
        if duplicate:
            return True, {"rejected": str(error)}
        raise
    row = next(row for row in result["rows"] if row["object"] == "201/501")
    observed = dict(unauthorized=result["unauthorized"], unfinished=result["counts"]["unfinished"],
                    result_object=row["result_object"])
    if duplicate:
        return result["counts"]["unfinished"] == 1 and bool(result["unauthorized"]), observed
    return observed == dict(unauthorized=[], unfinished=0, result_object="202/501"), observed


def regressions_1a(root):
    cases = [
        ("SU frozen panel UV offset alone triggers out-of-scope and ledger block", lambda p: su_face_regression(p, "offset")),
        ("SU frozen panel swapped face materials with same set triggers block", lambda p: su_face_regression(p, "swap")),
        ("Embedded audit requiring batch blocks when --audit and --ledger omitted", lambda p: gate_regression(p, embedded=True)),
        ("Bound change plan cannot omit ledger", lambda p: gate_regression(p, bound=True)),
        ("Bound reorganization plan with ledger still requires organization expectations", lambda p: gate_regression(p, bound=True, organization=True)),
        ("Explicit --audit mismatch with embedded audit cannot bypass", lambda p: gate_regression(p, embedded=True, override=True)),
        ("SU reparent verifies new path by stable composite identity", su_identity_regression),
        ("SU duplicate composite identity cannot double-claim object", lambda p: su_identity_regression(p, duplicate=True)),
        ("Bound valid move plan and matching ledger launch normally", lambda p: gate_regression(p, bound=True, valid=True)),
        ("Reorganization plan with matching ledger and organization expectations passes", lambda p: gate_regression(p, bound=True, organization=True, valid=True)),
        ("Embedded clean no-change audit launches normally", lambda p: gate_regression(p, embedded=True, valid=True)),
        ("SU textured face missing UVQ sample must block", lambda p: su_invalid_uv_regression(p, "missing-uv", "absolute UVQ")),
        ("SU UVQ sample outside registered face must block", lambda p: su_invalid_uv_regression(p, "invalid-uv", "does not belong to native face")),
        ("Native receipt and ledger must match approved batch", lambda p: gate_regression(p, bound=True, wrong_batch=True)),
        ("Approved legacy business and registry ID mapping reconciles SU reparent", lambda p: su_identity_regression(p, legacy=True)),
        ("SU frozen panel float64 ULP drift and negative zero do not false-fail", lambda p: su_face_invariant_regression(p, "ulp-drift")),
        ("SU frozen panel uniformly scaled homogeneous UVQ remains invariant", lambda p: su_face_invariant_regression(p, "q-scaled")),
        ("SU frozen panel 1e-4 UV offset still blocks accurately", lambda p: su_face_regression(p, "tiny-offset")),
        ("SU textured face near-zero Q must block as missing absolute UVQ", lambda p: su_invalid_uv_regression(p, "near-zero-q", "absolute UVQ")),
        ("SU legacy su-face-evidence/1 batch profile requires baseline rebuild", su_legacy_profile_regression),
    ]
    passed, failed = [], []
    for index, (name, execute) in enumerate(cases, start=1):
        folder = root / str(index)
        folder.mkdir()
        try:
            passed_case, observed = execute(folder)
        except Exception as error:
            passed_case, observed = False, {"exception": repr(error)}
        if passed_case:
            passed.append(name)
        else:
            failed.append(dict(case=name, observed=observed))
    return passed, failed


class RenderJobFixture:
    def __init__(self, root):
        self.root = root
        self.scene, self.audit, self.visual = fixture(root / "R8")
        source = read(self.scene)
        self.model = root / "R8" / "current.skp"
        self.model.write_bytes(Path(source["model"]["path"]).read_bytes())
        self.old_model = root / "R7.skp"
        self.old_model.write_bytes(b"R7 model")
        source.update(host="SketchUp 26.2.243", model=ref(self.model),
                      scenes=["Camera A", "Camera B"], selected_scene="Camera A")
        write(self.scene, source)
        audit = read(self.audit)
        audit["rules"]["scope_change"]["rows"][0]["probe"]["baseline"] = ref(self.scene)
        write(self.audit, audit)
        self.asset = root / "texture.png"
        Image.new("RGB", (16, 16), (72, 42, 135)).save(self.asset)
        include = root / "shared.vrscene"
        include.write_text('BitmapBuffer mat { file="texture.png"; }\n', encoding="ascii")
        self.old_export = root / "R7-view-a.vrscene"
        self.old_export.write_text("// R7 unapproved export", encoding="ascii")
        self.old_image = root / "old-view-b.png"
        Image.new("RGB", (48, 48), (70, 40, 155)).save(self.old_image)
        self.job = root / "job.json"
        self.views = {}
        self.exports = {}
        for index, suffix in enumerate(("a", "b"), start=1):
            view_id = "view-" + suffix
            camera = dict(name="Camera " + suffix.upper(), eye=[index, 0, 3],
                          target=[2, 5, 2], up=[0, 0, 1], perspective=True, fov=55)
            self.views[view_id] = dict(
                id=view_id, camera=camera, settings=dict(width=48, height=48, engine="cpu"),
                output=str(root / (view_id + ".png")),
                export_receipt=str(root / (view_id + ".export.json")),
                render_receipt=str(root / (view_id + ".render.json")),
            )
            export = root / (view_id + ".vrscene")
            export.write_text('#include "shared.vrscene"\n', encoding="ascii")
            self.exports[view_id] = export
        write(self.job, dict(schema="dcc-render-job/1", job_id="job-r8", attempt_id="attempt-1",
                             host="su", model=ref(self.model), scene=ref(self.scene), audit=ref(self.audit),
                             views=list(self.views.values())))

    def record_exports(self):
        from render_job import record_export
        for view_id, view in self.views.items():
            record_export(self.job, view_id, self.exports[view_id],
                          dict(camera=view["camera"], model=ref(self.model)))

    def approve(self, view_id, *extra):
        folder = self.root / ("approve-" + view_id)
        code = main(["gate", "--stage", "render", "--job", str(self.job), "--view", view_id,
                     "--out", str(folder)] + list(extra))
        return code, folder / "render-approval.json", read(folder / "model-check.json")

    def image_and_run(self, view_id, *, identical=False):
        view = self.views[view_id]
        image = Path(view["output"])
        color = (135, 135, 135) if identical or view_id == "view-a" else (40, 130, 75)
        Image.new("RGB", (48, 48), color).save(image)
        log = self.root / ("approve-" + view_id) / "vray.log"
        log.write_text("Rendering completed\n0 errors, 0 warnings\n", encoding="ascii")
        staging = image.parent / ".su-vray-fixture" / image.name
        return dict(argv=["-sceneFile=" + str(self.exports[view_id]), "-imgFile=" + str(staging),
                          "-display=0", "-region=none", "-autoClose=1", "-verboseLevel=3",
                          "-imgWidth=48", "-imgHeight=48", "-rtEngine=0"],
                    image_sha256=digest(image), log=ref(log), renderer=dict(mode="cpu", matches_expected=True))

    def finish_views(self, *, identical=False):
        from render_job import finish
        self.record_exports()
        for view_id in self.views:
            code, approval, report = self.approve(view_id)
            if code != 0:
                raise ValueError(f"Positive render approval failed for {view_id}: {report['blockers']}")
            finish(approval, self.image_and_run(view_id, identical=identical))

    def deliver(self, *, missing=False, wrong=False, wrong_path=False):
        review = read(self.visual)
        template = review["views"][0]
        review["views"] = []
        for view_id, view in self.views.items():
            if missing and view_id == "view-b":
                continue
            image = Path(view["output"])
            if view_id == "view-b" and wrong:
                image = self.old_image
            if view_id == "view-b" and wrong_path:
                image = Path(self.views["view-a"]["output"])
            review["views"].append(dict(template, view_id=view_id, camera=view["camera"]["name"], image=ref(image)))
        write(self.visual, review)
        out = self.root / "deliver"
        code = main(["gate", "--stage", "deliver", "--job", str(self.job), "--visual", str(self.visual),
                     "--out", str(out)])
        return code, read(out / "model-check.json")


def render_wrong_export_regression(root):
    fixture = RenderJobFixture(root)
    fixture.record_exports()
    receipt_path = Path(fixture.views["view-a"]["export_receipt"])
    receipt = read(receipt_path)
    write(receipt_path, dict(receipt, model=ref(fixture.old_model), export=ref(fixture.old_export)))
    with mock.patch("preflight.subprocess.run") as launch:
        code, approval, report = fixture.approve("view-a")
    observed = dict(code=code, launched=launch.called, approval=approval.exists(), blockers=report["blockers"])
    return code == 2 and not launch.called and not approval.exists(), observed


def render_unbound_command_regression(root):
    fixture = RenderJobFixture(root)
    fixture.record_exports()
    command = ["--", "vray.exe", "-sceneFile=" + str(fixture.old_export)]
    with mock.patch("preflight.subprocess.run", return_value=mock.Mock(returncode=0)) as launch:
        code, approval, report = fixture.approve("view-a", *command)
    observed = dict(code=code, launched=launch.called, approval=approval.exists(), blockers=report["blockers"])
    return code == 2 and not launch.called and not approval.exists(), observed


def render_delivery_regression(root, *, missing=False, wrong=False, missing_receipt=False,
                               identical=False, wrong_path=False, renderer_tampered=False):
    fixture = RenderJobFixture(root)
    fixture.finish_views(identical=identical)
    receipt = Path(fixture.views["view-b"]["render_receipt"])
    if missing_receipt:
        receipt.unlink()
    if renderer_tampered:
        write(receipt, dict(read(receipt), renderer=dict(mode="rtx", matches_expected=True)))
    code, report = fixture.deliver(missing=missing, wrong=wrong, wrong_path=wrong_path)
    rejected = missing or wrong or missing_receipt or wrong_path or renderer_tampered
    passed = code == 2 and not report["allowed"] if rejected else code == 0 and report["allowed"]
    return passed, dict(code=code, allowed=report["allowed"], blockers=report["blockers"])


def render_dependency_regression(root):
    fixture = RenderJobFixture(root)
    fixture.record_exports()
    receipt = read(Path(fixture.views["view-a"]["export_receipt"]))
    included = {Path(item["path"]).name for item in receipt["dependencies"]}
    if not {"shared.vrscene", "texture.png"}.issubset(included):
        return False, {"registered_dependencies": sorted(included)}
    fixture.asset.write_bytes(b"different external texture on the same path")
    code, approval, report = fixture.approve("view-a")
    return code == 2 and not approval.exists(), dict(code=code, blockers=report["blockers"])


def render_effective_args_regression(root):
    from render_job import finish
    fixture = RenderJobFixture(root)
    fixture.record_exports()
    code, approval, report = fixture.approve("view-a")
    if code != 0:
        return False, dict(code=code, blockers=report["blockers"])
    run = fixture.image_and_run("view-a")
    run["argv"][run["argv"].index("-imgWidth=48")] = "-imgWidth=47"
    try:
        finish(approval, run)
    except (ValueError, OSError) as error:
        missing = not Path(fixture.views["view-a"]["render_receipt"]).exists()
        return missing, dict(error=str(error), accepted_receipt=not missing)
    return False, {"accepted_receipt": True}


def render_renderer_regression(root, actual):
    from render_job import finish
    fixture = RenderJobFixture(root)
    view = fixture.views["view-a"]
    view["settings"].update(engine="cuda", cuda_device_mode="hybrid")
    write(fixture.job, dict(read(fixture.job), views=list(fixture.views.values())))
    fixture.record_exports()
    code, approval, report = fixture.approve("view-a")
    if code != 0 or read(approval).get("renderer_modes") != ["cuda-hybrid"]:
        return False, dict(code=code, blockers=report["blockers"])
    run = fixture.image_and_run("view-a")
    run["argv"][run["argv"].index("-rtEngine=0")] = "-rtEngine=5"
    if actual is None:
        run.pop("renderer")
    else:
        run["renderer"]["mode"] = actual
    receipt = Path(view["render_receipt"])
    try:
        finish(approval, run)
    except ValueError as error:
        return actual != "cuda-hybrid" and not receipt.exists() and "readback" in str(error), dict(error=str(error))
    observed = read(receipt).get("renderer")
    return actual == "cuda-hybrid" and observed == run["renderer"], dict(renderer=observed)


def render_legacy_production_regression(root):
    fixture = RenderJobFixture(root)
    source = ["--scene", str(fixture.scene), "--audit", str(fixture.audit)]
    render_out = root / "legacy-render"
    render_args = ["gate", "--stage", "render", "--out", str(render_out)] + source
    with mock.patch("preflight.subprocess.run", return_value=mock.Mock(returncode=0)) as launch:
        render_code = main(render_args + ["--", "vray.exe", "-sceneFile=" + str(fixture.old_export)])
    deliver_out = root / "legacy-deliver"
    image = read(fixture.visual)["views"][0]["image"]["path"]
    deliver_code = main(["gate", "--stage", "deliver", "--out", str(deliver_out), "--visual",
                         str(fixture.visual), "--image", image] + source)
    observed = dict(render_code=render_code, launched=launch.called, deliver_code=deliver_code,
                    render_blockers=read(render_out / "model-check.json")["blockers"],
                    deliver_blockers=read(deliver_out / "model-check.json")["blockers"])
    return render_code == 2 and deliver_code == 2 and not launch.called, observed


def regressions_1b(root):
    cases = [
        ("R8 gate rejects receipt bound to R7 model and export", render_wrong_export_regression),
        ("Job-bound render gate rejects trailing R7 render command", render_unbound_command_regression),
        ("SU native render and delivery reject legacy bypass without job manifest", render_legacy_production_regression),
        ("Two-view delivery rejects missing visual receipt for second view", lambda folder: render_delivery_regression(folder, missing=True)),
        ("Two-view delivery rejects stale PNG swapped into second view", lambda folder: render_delivery_regression(folder, wrong=True)),
        ("Two-view delivery rejects missing render receipt for second view", lambda folder: render_delivery_regression(folder, missing_receipt=True)),
        ("Two-view delivery rejects tampered renderer receipt", lambda folder: render_delivery_regression(folder, renderer_tampered=True)),
        ("Same-job two-view export, run, and visual review pass end-to-end", render_delivery_regression),
        ("Two byte-identical images deliver via distinct view output paths",
         lambda folder: render_delivery_regression(folder, identical=True)),
        ("Same image hash cannot substitute another view's output path",
         lambda folder: render_delivery_regression(folder, identical=True, wrong_path=True)),
        ("Mutated indirect texture invalidates export approval", render_dependency_regression),
        ("Submitted image width mismatch fails render receipt", render_effective_args_regression),
        ("Formal CUDA hybrid receipt rejects CPU-only execution", lambda folder: render_renderer_regression(folder, "cuda-cpu")),
        ("Formal CUDA hybrid receipt requires renderer log readback", lambda folder: render_renderer_regression(folder, None)),
        ("Formal CUDA hybrid receipt records actual device mode", lambda folder: render_renderer_regression(folder, "cuda-hybrid")),
    ]
    passed, failed = [], []
    for index, (name, execute) in enumerate(cases, start=1):
        folder = root / str(index)
        folder.mkdir()
        try:
            passed_case, observed = execute(folder)
        except Exception as error:
            passed_case, observed = False, {"exception": repr(error)}
        if passed_case:
            passed.append(name)
        else:
            failed.append(dict(case=name, observed=observed))
    return passed, failed


class CrossHostRenderFixture(RenderJobFixture):
    def __init__(self, root, adapter):
        super().__init__(root)
        self.adapter = adapter
        host, suffix, label = (("blender", ".blend", "Blender") if adapter == "blender-background"
                               else ("max", ".max", "3ds Max"))
        saved = self.model.with_suffix(suffix)
        saved.write_bytes(self.model.read_bytes())
        self.model = saved
        source = dict(read(self.scene), host=label, model=ref(saved))
        write(self.scene, source)
        audit = read(self.audit)
        audit["rules"]["scope_change"]["rows"][0]["probe"]["baseline"] = ref(self.scene)
        write(self.audit, audit)
        spec = dict(read(self.job), host=host, model=ref(saved), scene=ref(self.scene), audit=ref(self.audit))
        for index, view in enumerate(self.views.values(), start=1):
            matrix = [1, 0, 0, 0, 1, 0, 0, 0, 1, index, 2, 3]
            if host == "blender":
                matrix = [1, 0, 0, index, 0, 1, 0, 2, 0, 0, 1, 3, 0, 0, 0, 1]
            view["adapter"] = adapter
            view["camera"] = dict(name=view["camera"]["name"], matrix=matrix,
                                  projection="perspective", optics={"fov": 55.0})
            if adapter == "max-standalone":
                view["settings"].update(threads=4, preset="draft", native={"sampler": 3})
            elif adapter == "max-spa":
                view["settings"].update(engine="vray", native={"output_on": False, "frame_ticks": 0})
            else:
                view["settings"].update(engine="CYCLES", scene="Scene", view_layer="ViewLayer",
                                        frame=1, native={"samples": 8})
            if adapter != "max-standalone":
                view["dependencies"] = [ref(self.asset)]
        spec["views"] = list(self.views.values())
        write(self.job, spec)

    def observe(self, view_id):
        view = self.views[view_id]
        return dict(camera=view["camera"], model=ref(self.model), settings=view["settings"],
                    dependencies=[ref(self.asset)])

    def record_exports(self):
        from render_job import prepare_native, record_export
        for view_id in self.views:
            snapshot = self.observe(view_id)
            if self.adapter == "max-standalone":
                record_export(self.job, view_id, self.exports[view_id], snapshot)
            else:
                prepare_native(self.job, view_id, snapshot)

    def dispatch(self, view_id):
        from render_job import render_stage
        view = self.views[view_id]
        stage = render_stage(view["output"])
        if self.adapter == "max-standalone":
            argv = ["-sceneFile=" + str(self.exports[view_id]), "-imgFile=" + str(stage),
                    "-imgWidth=48", "-imgHeight=48", "-region=none", "-display=0",
                    "-numThreads=4", "-autoClose=1", "-rtEngine=0"]
            return dict(argv=argv, staged_image=str(stage))
        return dict(native=self.observe(view_id), staged_image=str(stage))

    def complete(self, view_id, *, dispatch=None):
        from render_job import finish, verify_submission
        if dispatch is None:
            dispatch = self.dispatch(view_id)
        approval = self.root / ("approve-" + view_id) / "render-approval.json"
        verify_submission(approval, dispatch)
        image = Path(dispatch["staged_image"])
        Image.new("RGB", (48, 48), (60, 70, 80)).save(image)
        log = approval.parent / "renderer.log"
        log.write_text("fixture render completed\n", encoding="ascii")
        finish(approval, dict(dispatch, image_sha256=digest(image), log=ref(log)))
        return not image.exists() and Path(self.views[view_id]["output"]).exists()


def cross_host_delivery(folder, adapter):
    sample = CrossHostRenderFixture(folder, adapter)
    sample.record_exports()
    for view_id in sample.views:
        code, _, report = sample.approve(view_id)
        if code or not sample.complete(view_id):
            return False, report
    code, report = sample.deliver()
    return code == 0 and len(report["delivered_views"]) == 2, {"code": code, "blockers": report["blockers"]}


def cross_host_late_dependency(folder, adapter):
    from render_job import verify_submission
    sample = CrossHostRenderFixture(folder, adapter)
    sample.record_exports()
    code, approval, report = sample.approve("view-a")
    if code:
        return False, report
    dispatch = sample.dispatch("view-a")
    sample.asset.write_bytes(b"dependency changed after approval")
    try:
        verify_submission(approval, dispatch)
    except (ValueError, OSError) as error:
        return True, {"error": str(error)}
    return False, {"unexpected_launch_permission": True}


def cross_host_wrong_export(folder):
    from render_job import verify_submission
    sample = CrossHostRenderFixture(folder, "max-standalone")
    sample.record_exports()
    code, approval, report = sample.approve("view-a")
    if code:
        return False, report
    dispatch = sample.dispatch("view-a")
    dispatch["argv"][0] = "-sceneFile=" + str(sample.old_export)
    try:
        verify_submission(approval, dispatch)
    except ValueError as error:
        return True, {"error": str(error)}
    return False, {"unexpected_launch_permission": True}


def cross_host_unapproved_asset(folder):
    from render_job import prepare_native
    sample = CrossHostRenderFixture(folder, "max-spa")
    view = sample.views["view-a"]
    asset = folder / "different-texture.png"
    asset.write_bytes(b"not listed at approval")
    observed = dict(sample.observe("view-a"), dependencies=[ref(asset)])
    try:
        prepare_native(sample.job, view["id"], observed)
    except ValueError as error:
        return not Path(view["export_receipt"]).exists(), {"error": str(error)}
    return False, {"unexpected_native_receipt": True}


def toolkit_wrong_native_export(folder):
    toolkit_env = os.environ.get("MAX_VRAY_TOOLKIT_DIR")
    if toolkit_env and (Path(toolkit_env) / "tests" / "test_pipeline.py").is_file():
        fixture = runpy.run_path(str(Path(toolkit_env) / "tests" / "test_pipeline.py"))["PipelineTests"]()
        fixture.setUp()
        try:
            prior = folder / "R7.vrscene"
            prior.write_text("// superseded export\n", encoding="ascii")

            def point_to_previous_attempt(exported, receipt, details, *_):
                exported.update(ok=True, state="completed", exit_code=0)
                details.update(output=str(prior), sha256=digest(prior))

            fixture.mutate = point_to_previous_attempt
            result, launch = fixture.run_pipeline(allow=False)
            error = str(result.get("error", ""))
            return not result["ok"] and not launch.called and "current job preview.vrscene" in error, {
                "error": error, "standalone_launched": launch.called}
        finally:
            fixture.doCleanups()
    sample = CrossHostRenderFixture(folder, "max-standalone")
    sample.record_exports()
    receipt_path = Path(sample.views["view-a"]["export_receipt"])
    receipt = read(receipt_path)
    write(receipt_path, dict(receipt, export=ref(sample.old_export)))
    code, approval, report = sample.approve("view-a")
    return code == 2 and not approval.exists(), {"code": code, "blockers": report["blockers"]}


def blender_missing_camera(folder):
    from render_job import prepare_native
    sample = CrossHostRenderFixture(folder, "blender-background")
    runner = (Path(__file__).resolve().parents[2] / "commercial-render-output-grading" / "references"
              / "playbooks" / "blender-rendering" / "scripts" / "render_blender_job.py")
    if runner.is_file():
        worker = runpy.run_path(str(runner))["worker"]
        unrelated = SimpleNamespace(type="CAMERA", name="Unapproved camera")
        context = SimpleNamespace(scene=SimpleNamespace(camera=None, objects={unrelated.name: unrelated}),
                                  view_layer=SimpleNamespace(), evaluated_depsgraph_get=lambda: None)
        launch = mock.Mock(return_value={"FINISHED"})
        bpy = SimpleNamespace(app=SimpleNamespace(background=True),
                              context=context, data=SimpleNamespace(filepath=str(sample.model), is_dirty=False,
                                                                   objects=[unrelated]),
                              ops=SimpleNamespace(render=SimpleNamespace(render=launch)))
        try:
            with mock.patch.dict(sys.modules, {"bpy": bpy}):
                worker(sample.job, "view-a", folder / "approval")
        except ValueError as error:
            no_receipt = not Path(sample.views["view-a"]["export_receipt"]).exists()
            return not launch.called and no_receipt and bool(str(error)), {
                "error": str(error), "blender_launched_render": launch.called, "native_receipt": not no_receipt}
        return False, {"blender_launched_render": launch.called}
    observed = sample.observe("view-a")
    observed["camera"] = dict(observed["camera"], name="Unapproved camera")
    try:
        prepare_native(sample.job, "view-a", observed)
    except ValueError as error:
        no_receipt = not Path(sample.views["view-a"]["export_receipt"]).exists()
        return no_receipt and "camera" in str(error).lower(), {
            "error": str(error), "native_receipt": not no_receipt}
    return False, {"unexpected_native_receipt": True}


def max_readable_camera_optics(_):
    from render_job import max_camera
    node = SimpleNamespace(camera_class="FreeCamera", name="Fixture", fov=53.0,
                           transform=[[1, 0, 0], [0, 1, 0], [0, 0, 1], [3, 5, 7]])
    rt = SimpleNamespace(classOf=lambda camera: camera.camera_class,
                         isProperty=lambda camera, name: hasattr(camera, name),
                         getRow=lambda matrix, one_based: matrix[one_based - 1])
    camera = max_camera(rt, node)
    node.camera_class, node.specify_fov = "Physical", False
    try:
        max_camera(rt, node)
    except ValueError as error:
        return camera["matrix"][-3:] == [3, 5, 7] and camera["optics"]["fov"] == 53.0, {
            "standard_camera": camera, "physical_auto_fov": str(error)}
    return False, {"unexpected_manual_fov_readback": True}


def regressions_1b_hosts(root):
    cases = [
        ("Max export validation rejects prior-round export path", toolkit_wrong_native_export),
        ("Max rejects disabled manual FOV on Physical camera", max_readable_camera_optics),
        ("Max Standalone rejects submission pointing to stale export after approval", cross_host_wrong_export),
        ("Max Standalone rejects submission after late dependency mutation",
         lambda folder: cross_host_late_dependency(folder, "max-standalone")),
        ("Max SPA rejects unapproved dependency in native readback", cross_host_unapproved_asset),
        ("Blender rejects missing or unapproved scene camera without auto-selecting", blender_missing_camera),
        ("Blender rejects submission after late dependency mutation",
         lambda folder: cross_host_late_dependency(folder, "blender-background")),
        ("Max Standalone two-view job passes shared delivery gate",
         lambda folder: cross_host_delivery(folder, "max-standalone")),
        ("Max SPA two-view direct native model passes per-view delivery",
         lambda folder: cross_host_delivery(folder, "max-spa")),
        ("Blender shared approved blend verifies each view through delivery",
         lambda folder: cross_host_delivery(folder, "blender-background")),
    ]
    passed, failed = [], []
    for index, (name, execute) in enumerate(cases, start=1):
        folder = root / str(index)
        folder.mkdir()
        try:
            result, observed = execute(folder)
        except Exception as error:
            result, observed = False, {"exception": repr(error)}
        if result:
            passed.append(name)
        else:
            failed.append({"case": name, "observed": observed})
    return passed, failed


def finish_seam_fixture(root, fault, *, adapter=None):
    """Provide a real groove topology in synthetic sidecars, independent of native exporters."""
    fixture = CrossHostRenderFixture(root, adapter) if adapter else RenderJobFixture(root)
    source = read(fixture.scene)
    audit = read(fixture.audit)
    texture_id = "971"
    texture_sha = digest(fixture.asset)
    source["materials"].append(dict(id=texture_id, name="Witness finish",
                                    textures=[ref(fixture.asset, width_mm=100, height_mm=100)]))
    zone_ref = dict(uid="zone-finish", sub_id="self")
    seam_ref = dict(uid="seam-900", sub_id="self")
    status = dict(status="confirmed", evidence_refs=["approved-sheet"])
    source_sheet = root / "approved-sheet.txt"
    source_sheet.write_text("Fixture plan, elevation and section R1\n", encoding="ascii")
    layout = dict(frame_id="project", native_to_project=I, zones=[dict(zone_ref, **status, level_uid="level-trial",
                                                 room_refs=["room-trial"], surface_refs=[])],
                  surfaces=[], seam_sets=[], keepouts=[])
    tolerances = dict(line_mm=1, station_mm=1, direction_deg=1, min_coverage_ratio=1,
                      width_mm=0.1, depth_mm=0.1, elevation_mm=1, uv_phase_cycles=0.02,
                      uv_direction_deg=1, uv_scale_ratio=0.02)
    seam = dict(seam_ref, **status, zone_ref=zone_ref, members=[], pairs=[], tolerances=tolerances)
    if fault == "pending-field":
        seam["field_evidence"] = [dict(pointer="/tolerances/station_mm", status="pending", evidence_refs=[])]
    layout["seam_sets"].append(seam)
    cases = (
        ("wall", [0, 0, 2700], [0, 0, -1], [0, 1, 0], 2700, 1),
        ("floor", [0, 0, 0], [0, 1, 0], [0, 0, 1], 400, 1),
        ("ceiling", [0, 0, 2700], [0, -1, 0], [0, 0, -1], 400, -1),
    )
    proof_rows, native_nodes = [], {}
    for index, (role, origin, axis_t, normal, length, station_direction) in enumerate(cases, 1):
        surface_ref = dict(uid=role + "-finish", sub_id="self")
        host_ref = dict(uid=role + "-host", sub_id="self")
        station_end = station_direction * length
        bounds_st = [[600, 0], [1200, 0], [1200, station_end], [600, station_end]]
        surface = dict(surface_ref, **status, role=role, host_ref=host_ref,
                       plane=dict(origin_mm=origin, axis_s=[1, 0, 0], axis_t=axis_t, normal=normal),
                       boundary_st_mm=bounds_st,
                       setout=dict(origin_st_mm=[900, 0], direction_st=[0, station_direction],
                                   control_lines_st_mm=[[[900, 0], [900, station_end]]],
                                   module_mm=[100, 100], remainder_edge=1))
        if role == "wall":
            surface["finished_side"] = "right"
            surface["floor_ref"] = dict(uid="floor-finish", sub_id="self")
            surface["ceiling_ref"] = dict(uid="ceiling-finish", sub_id="self")
        elif role == "floor":
            surface["ffl_z_mm"] = 0
        else:
            surface["ceiling_finish_z_mm"] = 2700
        layout["zones"][0]["surface_refs"].append(surface_ref)
        layout["surfaces"].append(surface)

        instance = str(700 + index)
        center = 912 if fault == "geometry" and role == "floor" else 900
        plate_xs = (600, center - 2, center + 2, 1200)
        uv_shift = 0.20 if fault == "uv" and role == "ceiling" else 0
        break_phase = 0.30 if fault == "approved-break" and role == "ceiling" else 0

        def point(s, station, depth=0):
            return [origin[i] + (s if i == 0 else 0) + station * station_direction * axis_t[i]
                    - depth * normal[i] for i in range(3)]

        # In section order, the five strips are finish, reveal, groove bottom, reveal, finish.
        section = [(plate_xs[0], 0), (plate_xs[1], 0), (plate_xs[1], 3),
                   (plate_xs[2], 3), (plate_xs[2], 0), (plate_xs[3], 0)]
        solid_faces = []
        mesh = root / (role + ".bin")
        face_map = root / (role + ".materials.bin")
        legacy_uv = root / (role + ".uv.jsonl")
        with mesh.open("wb") as geometry, face_map.open("wb") as materials, legacy_uv.open("w", encoding="utf8") as uv_rows:
            for face_index, ((x0, d0), (x1, d1)) in enumerate(zip(section, section[1:])):
                face_pid = index * 100 + face_index + 1
                polygon = [point(x0, 0, d0), point(x1, 0, d1), point(x1, length, d1), point(x0, length, d0)]
                winding = (0, 1, 2, 0, 2, 3) if station_direction > 0 else (0, 2, 1, 0, 3, 2)
                triangles = [polygon[i] for i in winding]
                geometry.write(struct.pack("<qii18f", face_pid, 1, 2, *(v for p in triangles for v in p)))
                material_pid = int(texture_id) if face_index in (0, 4) else 0
                materials.write(struct.pack("<qqqi", face_pid, material_pid, 0, 1))
                if material_pid:
                    first = triangles[:3]
                    phase = uv_shift + (break_phase if face_index == 4 else 0)
                    native_uv = [[(p[0] - center) / 100 + phase,
                                  sum((p[i] - origin[i]) * axis_t[i] for i in range(3)) * station_direction / 100, 1]
                                 for p in first]
                    uv_rows.write(json.dumps(dict(face=face_pid, xyz=first, front_uvq=native_uv,
                                                  back_uvq=native_uv)) + "\n")
                solid_faces.append(face_pid)
        source["meshes"][instance] = ref(mesh, format="skp-mesh-v1", faces=5, visible_faces=5,
                                          face_bindings=ref(face_map, format="little-endian int64 face/front/back persistent IDs (0 inherits); int32 visible"),
                                          uv=ref(legacy_uv, format="jsonl-native-face-three-point-uvq"))
        corners = [point(s, station, depth) for s, depth in section for station in (0, length)]
        limits = [[get(axis) for axis in zip(*corners)] for get in (min, max)]
        source["objects"].append(dict(id=instance, name=role, mesh=instance, visible=True, parent=None,
                                      world=I, materials=[texture_id], bounds_mm=limits,
                                      uid=host_ref["uid"], sub_id=host_ref["sub_id"]))
        native_nodes[instance] = dict(host_ref, name=role, kind="group", parent=None, definition=instance)
        edges = {}
        for edge_index, (name, (s, depth)) in enumerate(zip(
                ("lip_a", "bottom_a", "bottom_b", "lip_b"), section[1:-1])):
            edge_pid = 2000 + index * 100 + edge_index
            edges[name] = [dict(pid=edge_pid, points_mm=[point(s, 0, depth), point(s, length, depth)],
                                face_pids=solid_faces[edge_index:edge_index + 2])]

        planned, observed = [], []
        for lip_index, (lip, direction) in enumerate((("lip_a", -1), ("lip_b", 1))):
            lip_x = center + direction * 2
            for number, (station, inset) in enumerate(((25, 8), (125, 8), (25, 18)), 1):
                witness_id = f"{lip}-{number}"
                sample_x = lip_x + direction * inset
                approved_phase = break_phase if lip == "lip_b" else 0
                u, v = (sample_x - center) / 100 + approved_phase, station / 100
                planned.append(dict(id=witness_id, lip=lip, station_mm=station, inset_mm=inset,
                                    side="front", expected_uv=[u, v]))
                observed.append(dict(id=witness_id, face_pid=solid_faces[0 if lip_index == 0 else 4],
                                     side="front", material_id=texture_id, texture_sha256=texture_sha,
                                     point_mm=point(sample_x, station), uvq=[(u + uv_shift) * 2, v * 2, 2],
                                     mapping="positioned"))
        seam["members"].append(dict(id=role, surface_ref=surface_ref,
                                    points_st_mm=[[900, 0], [900, station_end]],
                                    joint_profile=dict(width_mm=4, depth_mm=3),
                                    uv=dict(mode="approved_break" if break_phase else "align_to_joint",
                                            texture_sha256=texture_sha,
                                            repeat_mm=[100, 100], wrap="repeat", allow_mirror=False,
                                            witnesses=planned)))
        proof_rows.append(dict(seam_ref=seam_ref, member_id=role, instance_path=instance,
                               edges=edges, witnesses=observed))

    for other, wall_end, elevation in (("floor", "end", 0), ("ceiling", "start", 2700)):
        seam["pairs"].append(dict(id="wall-" + other, a_member_id="wall", b_member_id=other,
                                  a_end=wall_end, b_end="start", origin_mm=[0, 0, elevation], axis=[1, 0, 0],
                                  station_range_mm=[600, 1200], expected_offset_mm=0))
    approved = root / "fixture.space-model.json"
    write(approved, dict(schema="space-model/v0", project_id="fixture", approved_revision="R1",
                         frame=dict(id="project", unit="mm", handedness="right", up_axis="+Z",
                                    status="confirmed", origin=[0, 0, 0], basis_x=[1, 0, 0],
                                    basis_y=[0, 1, 0], basis_z=[0, 0, 1]),
                         levels=[dict(uid="level-trial", sub_id="self", elevation_mm=0)],
                         rooms=[dict(uid="room-trial", sub_id="self", level_uid="level-trial")],
                         walls=[], openings=[], parts=[], checks=[],
                         evidence=[dict(id="approved-sheet", tier="T1", kind="drawing", ref=str(source_sheet),
                                        locator="fixture plan, elevation, section", revision="R1",
                                        sha256=digest(source_sheet))], finish_layout=layout))
    native = root / "native-finish-seams.json"
    doc = dict(schema="dcc-finish-seams-native/1", host="su", version="26.2.243",
               model_sha256=digest(fixture.model), layout_sha256=digest(approved), frame_id="project",
               native_to_project=I, rows=proof_rows)
    if fault == "stale-model":
        doc["model_sha256"] = "0" * 64
    elif fault == "stale-layout":
        doc["layout_sha256"] = "0" * 64
    elif fault == "partial":
        proof_rows.pop()
    elif fault == "duplicate":
        proof_rows.append(proof_rows[0])
    elif fault == "zero-q":
        proof_rows[2]["witnesses"][0]["uvq"][2] = 0
    elif fault == "detached-edge":
        proof_rows[0]["edges"]["lip_a"][0]["points_mm"][0][0] -= 8
    write(native, doc)
    if fault not in {"missing-audit", "legacy"}:
        audit["finish_seams"] = dict(layout=ref(approved), required=True, zone_refs=[zone_ref])
    if fault not in {"missing-native", "legacy"}:
        source["finish_seam_evidence"] = ref(native)
    if fault == "sidecar-hash":
        native.write_bytes(native.read_bytes() + b"\n")
    source["organization"] = dict(schema="dcc-organization-native/1", host="su", nodes=native_nodes,
                                  raw_tag_violations=[], contexts={})
    for field in ("native_objects", "exported_objects", "native_visible_objects", "exported_visible_objects"):
        source["coverage"][field] += len(cases)
    for field in ("native_unique_faces", "native_visible_face_occurrences", "exported_visible_face_occurrences"):
        source["coverage"][field] += len(cases) * 5
    write(fixture.scene, source)
    audit["rules"]["scope_change"]["rows"][0]["probe"]["baseline"] = ref(fixture.scene)
    write(fixture.audit, audit)
    write(fixture.job, dict(read(fixture.job), scene=ref(fixture.scene), audit=ref(fixture.audit)))
    if not adapter:
        fixture.record_exports()
    return fixture, approved, native


def max_fixture_mesh(source, member, surface, root, texture, uv_shift):
    """Reformat the test's physical groove as a triangulated snapshot with a nondefault UV channel."""
    instance = member["instance_path"]
    mesh = source["meshes"][instance]
    contents = Path(mesh["path"]).read_bytes()
    record = struct.Struct("<qii18f")
    faces, vertices, triangles, exported = {}, {}, {}, []
    finish_faces = {member["edges"]["lip_a"][0]["face_pids"][0],
                    member["edges"]["lip_b"][0]["face_pids"][-1]}
    center = sum(member["edges"][lip][0]["points_mm"][0][0] for lip in ("lip_a", "lip_b")) / 2
    origin, station_axis = (surface["plane"][key] for key in ("origin_mm", "axis_t"))
    station_sign = 1 if surface["role"] != "ceiling" else -1
    for logical_face, visible, count, *positions in record.iter_unpack(contents):
        if (visible, count) != (1, 2):
            raise ValueError("Invalid synthetic groove topology")
        ids = []
        for offset in (0, 9):
            points = [list(positions[start:start+3]) for start in range(offset, offset + 9, 3)]
            raw_id = len(exported) + 1
            ids.append(raw_id)
            v_ids = [vertices.setdefault(tuple(point), len(vertices) + 1) for point in points]
            material = "971" if logical_face in finish_faces else None
            tri = dict(face=raw_id, xyz=points, vertex_ids=v_ids, front=material, back=material,
                       uv=[[0, 0], [0, 0], [0, 0]])
            if material:
                uv = [[(p[0] - center) / 100 + uv_shift,
                       station_sign * sum((p[i] - origin[i]) * station_axis[i] for i in range(3)) / 100]
                      for p in points]
                tri["finish_mapping"] = dict(channel=2, texture_sha256=texture, uv=uv)
            triangles[raw_id] = points
            exported.append(tri)
        faces[logical_face] = ids
    from seam_checks import on_triangle
    member["face_triangles"] = faces
    pairs = {tuple(sorted(pair)) for row in exported for pair in combinations(row["vertex_ids"], 2)}
    edge_ids = {pair: index for index, pair in enumerate(sorted(pairs), 1)}
    for edges in member["edges"].values():
        for edge in edges:
            edge["vertex_ids"] = [vertices[tuple(point)] for point in edge["points_mm"]]
            edge["pid"] = edge_ids[tuple(sorted(edge["vertex_ids"]))]
    for witness in member["witnesses"]:
        triangle = next(idx for idx in faces[witness["face_pid"]] if on_triangle(witness["point_mm"], triangles[idx]))
        witness.update(triangle_pid=triangle, map_channel=2, mapping="explicit",
                       uvq=[witness["uvq"][0] / 2, witness["uvq"][1] / 2, 1])
    path = root / (surface["role"] + ".max-triangles.jsonl")
    path.write_text("".join(json.dumps(row) + "\n" for row in exported), encoding="utf-8")
    source["meshes"][instance] = ref(path, format="jsonl-triangles-v1", faces=len(exported),
                                     visible_faces=len(exported), triangles=len(exported))
    for field in ("native_unique_faces", "native_visible_face_occurrences", "exported_visible_face_occurrences"):
        source["coverage"][field] += len(exported) - mesh["faces"]


def max_finish_seam_fixture(root, fault):
    physical_fault = fault if fault in {"geometry", "uv"} else "good"
    adapter = "max-standalone" if fault.startswith("standalone") else "max-spa"
    fixture, approved, native = finish_seam_fixture(root, physical_fault, adapter=adapter)
    source, audit, doc = read(fixture.scene), read(fixture.audit), read(native)
    context = dict(frame_ticks=0, renderer_class="VRay")
    source.update(host_version="Max 2027 native fixture", finish_seam_context=context)
    source["organization"]["host"] = "max"
    doc.update(host="max", version=source["host_version"], context=dict(context))
    surfaces = {surface["role"]: surface for surface in read(approved)["finish_layout"]["surfaces"]}
    for member in doc["rows"]:
        role = member["member_id"]
        uv_shift = 0.20 if fault == "uv" and role == "ceiling" else 0
        max_fixture_mesh(source, member, surfaces[role], root, digest(fixture.asset), uv_shift)

    first = doc["rows"][0]
    native_owner = next(row for row in source["objects"] if row["id"] == first["instance_path"])
    native_host = dict(id="999", name="Native parent", parent=None, mesh=None, visible=True, world=I)
    source["objects"].append(native_host)
    host_identity = source["organization"]["nodes"].pop(native_owner["id"])
    source["organization"]["nodes"][native_host["id"]] = host_identity
    native_owner.pop("uid")
    native_owner.pop("sub_id")
    native_owner.update(parent=None if fault == "wrong-host" else native_host["id"])
    for field in ("native_objects", "exported_objects", "native_visible_objects", "exported_visible_objects"):
        source["coverage"][field] += 1
    if fault == "edge-topology":
        first["edges"]["lip_a"][0]["vertex_ids"] = first["edges"]["lip_b"][0]["vertex_ids"]
    elif fault == "edge-id":
        first["edges"]["lip_a"][0]["pid"] += 100
    elif fault == "fake-witness":
        first["witnesses"][0]["uvq"][0] += 0.2
    elif fault == "wrong-channel":
        first["witnesses"][0]["map_channel"] = 1
    elif fault == "wrong-version":
        doc["version"] = "different Max build"
    elif fault == "wrong-context":
        doc["context"]["frame_ticks"] = 160
    write(native, doc)
    source["finish_seam_evidence"] = ref(native)
    write(fixture.scene, source)
    audit["rules"]["scope_change"]["rows"][0]["probe"]["baseline"] = ref(fixture.scene)
    write(fixture.audit, audit)
    for view in fixture.views.values():
        settings = view["settings"]["native"]
        settings.update(context)
        if fault == "wrong-job-frame":
            settings["frame_ticks"] = 160
        elif fault == "wrong-job-renderer":
            settings["renderer_class"] = "DifferentRenderer"
        elif fault in ("missing-job-context", "standalone-missing"):
            del settings["renderer_class"]
    write(fixture.job, dict(read(fixture.job), scene=ref(fixture.scene), audit=ref(fixture.audit),
                            views=list(fixture.views.values())))
    fixture.record_exports()
    return fixture, approved, native


def max_job_context_regression(root, fault, reason):
    fixture, _, _ = max_finish_seam_fixture(root, fault)
    diagnostic = scan(Scene(fixture.scene), fixture.audit)
    code, approval, report = fixture.approve("view-a")
    check = diagnostic["checks"]["finish_seams"]
    valid = check["status"] == PASS and check["native_context"] == dict(frame_ticks=0, renderer_class="VRay")
    if reason is None:
        valid = valid and code == 0 and approval.exists() and not report["blockers"]
    else:
        blockers = report["blockers"]
        valid = (valid and code == 2 and not approval.exists() and len(blockers) == 1
                 and blockers[0]["rule"] == "gate" and reason in blockers[0]["reason"])
    return valid, {"gate": code, "blockers": report["blockers"], "native_context": check["native_context"]}


def panel_neighbor_regression(root, fault):
    fixture, _, native = max_finish_seam_fixture(root, "good")
    source, sidecar = read(fixture.scene), read(native)
    member = sidecar["rows"][0]
    wall = next(ob for ob in source["objects"] if ob["id"] == member["instance_path"])
    wall_mesh = source["meshes"][wall["mesh"]]
    snapshot = [json.loads(line) for line in Path(wall_mesh["path"]).read_text(encoding="utf8").splitlines()]
    panels = []
    for lip, panel_id in (("lip_a", "801"), ("lip_b", "802")):
        edge = member["edges"][lip][0]
        raw_ids = {face for logical_id in edge["face_pids"] for face in member["face_triangles"][str(logical_id)]}
        native_jsonl = [row for row in snapshot if row["face"] in raw_ids]
        panel_path = root / f"panel-{panel_id}.jsonl"
        panel_path.write_text("".join(json.dumps(row) + "\n" for row in native_jsonl), encoding="utf8")
        source["meshes"][panel_id] = ref(panel_path, format="jsonl-triangles-v1", faces=len(native_jsonl),
                                         triangles=len(native_jsonl))
        coords = [point for row in native_jsonl for point in row["xyz"]]
        bounds = [[select(axis) for axis in zip(*coords)] for select in (min, max)]
        owner = dict(uid=f"board-{panel_id}", sub_id="self")
        source["organization"]["nodes"][panel_id] = owner
        source["objects"].append(dict(wall, id=panel_id, mesh=panel_id, bounds_mm=bounds))
        source["coverage"]["native_unique_faces"] += len(native_jsonl)
        adjacent = [row["face"] for row in native_jsonl if set(edge["vertex_ids"]) <= set(row["vertex_ids"])]
        panel_pairs = sorted({tuple(sorted(pair)) for row in native_jsonl for pair in combinations(row["vertex_ids"], 2)})
        pid = panel_pairs.index(tuple(sorted(edge["vertex_ids"]))) + 1
        panels.append(dict(edge, role=lip, instance_path=panel_id, owner_ref=owner, face_pids=adjacent, pid=pid))
    duplicate = source["objects"][-2]
    source["objects"].append(dict(duplicate, id="803"))
    for field in ("native_objects", "exported_objects", "native_visible_objects", "exported_visible_objects"):
        source["coverage"][field] += 3
    for field in ("native_visible_face_occurrences", "exported_visible_face_occurrences"):
        source["coverage"][field] += sum(source["meshes"][mesh]["faces"] for mesh in ("801", "802", "801"))
    member["panel_edges"] = panels
    if fault == "owner":
        panels[0]["owner_ref"] = panels[1]["owner_ref"]
    elif fault == "edge":
        panels[0]["points_mm"] = [[point[0] - 8, *point[1:]] for point in panels[0]["points_mm"]]
    elif fault == "pid":
        panels[0]["pid"] += 100
    elif fault == "stale-layout":
        sidecar["layout_sha256"] = "0" * 64
    write(native, sidecar)
    write(fixture.scene, dict(source, finish_seam_evidence=ref(native)))
    out = root / "impact.json"
    target = "803" if fault == "target" else "801"
    code = main(["impact", "--scene", str(fixture.scene), "--target", target, "--audit", str(fixture.audit),
                 "--seam", "seam-900", "self", "--out", str(out)])
    if fault != "good":
        return code == 2 and not out.exists(), {"exit": code, "output": out.exists()}
    report = read(out) if out.exists() else {}
    objects = {item["object"]: item["reasons"] for item in report.get("objects", [])}
    proved = report.get("seam_neighbors", [{}])[0].get("objects")
    valid = (code == 0 and proved == ["702", "703", "801", "802"]
             and "approved_seam:seam-900/self" in objects.get("802", [])
             and objects.get("803") == ["old_bbox_candidate:801"])
    return valid, {"exit": code, "proved": proved, "objects": objects}


def aperture_regression(root, fault, expected):
    scene_path, audit_path, _ = fixture(root / "model")
    source, audit = read(scene_path), read(audit_path)
    fixed = fault == "fixed-window"
    role = "window" if fixed else "door"
    parts = [("opening", [150, 10, 0], [170, 12, 50]), ("frame", [149, 10, 0], [150, 12, 50]),
             ("support-wall", [148, 10, 0], [149, 12, 50]), (role, [150, 12, 0], [170, 14, 50])]
    if not fixed:
        parts.append(("leaf", [152, 12, 0], [169, 14, 50]))
    for name, low, high in parts:
        world = I.copy()
        for axis in range(3):
            world[axis * 5] = high[axis] - low[axis]
            world[axis * 4 + 3] = low[axis]
        source["objects"].append(dict(id=name, name=name, role=name, visible=True, mesh="box",
                                      world=world, bounds_mm=[low, high], parent=None, materials=["paint"]))
    for field in ("native_objects", "exported_objects", "native_visible_objects", "exported_visible_objects"):
        source["coverage"][field] += len(parts)
    for field in ("native_visible_face_occurrences", "exported_visible_face_occurrences"):
        source["coverage"][field] += len(parts) * 6
    write(scene_path, source)
    audit["rules"]["scope_change"]["rows"][0]["probe"]["baseline"] = ref(scene_path)

    def witness(obj, face, xyz):
        return dict(object=obj, face=face, point_mm=xyz)

    spec = dict(id=role, opening="opening", frame="frame", support="support-wall")
    approved = dict(mode="none")
    actual = dict(mode="none")
    if not fixed:
        spec["leaf"] = "leaf"
        approved = dict(mode="hinge", interval=[0, 90], min_clearance_mm=2)
        actual = dict(approved, min_clearance_mm=4, complete=fault != "incomplete-sweep",
                      method="fixture segment sweep", obstacles=["support-wall"])
    width = [witness("opening", 0, [150, 11, 0]), witness("opening", 0, [170, 11, 0])]
    if fault == "detached-point":
        width[0]["point_mm"][0] -= 5
    height = [witness("opening", 0, [160, 11, 0]), witness("opening", 1, [160, 11, 50])]
    anchors = [[witness("frame", 4, [149, 11, 25]), witness("support-wall", 5, [149, 11, 25])]]
    proof = root / "native-apertures.json"
    model_sha = "0" * 64 if fault == "stale" else source["model"]["sha256"]
    write(proof, dict(model_sha256=model_sha, targets=[role], rows=[dict(spec, width=width,
                                                                      height=height, anchors=anchors, sweep=actual)]))
    audit["apertures"] = dict(required=True, scope=[role], scope_source=ref(proof, pointer="/targets"), rows=[
        dict(spec, position_mm=[160, 11, 0], min_width_mm=21 if fault == "narrow" else 19,
             min_height_mm=49, max_anchor_gap_mm=1, sweep=approved, source=ref(proof, pointer="/rows/0")),
    ])
    write(audit_path, audit)
    return native_diagnostic_regression(root, scene_path, audit_path, "apertures", expected)


def light_strip_regression(root, fault, expected):
    scene_path, audit_path, _ = fixture(root / "model")
    source, audit = read(scene_path), read(audit_path)
    first = source["lights"][0]
    second = dict(first, id="strip-two", world_endpoints_mm=[[55, 2, 60], [100, 2, 60]])
    first["world_endpoints_mm"][1][0] = 40 if fault == "gap" else 60
    source["lights"].append(second)
    if fault == "missing":
        source["lights"].pop()
    elif fault == "unproven":
        second["direction_world"] = None
    elif fault == "wrong-direction":
        second["direction_world"] = [0, 0, 1]
    write(scene_path, source)
    audit["rules"]["scope_change"]["rows"][0]["probe"]["baseline"] = ref(scene_path)
    audit["rules"]["shelf_light"]["rows"][0]["probe"]["emitters_by_level"] = {"shelf2": ["strip", "strip-two"]}
    write(audit_path, audit)
    return native_diagnostic_regression(root, scene_path, audit_path, "shelf_light", expected)


def shared_service_regression(root, fault, expected):
    scene_path, audit_path, _ = fixture(root / "model")
    source, audit = read(scene_path), read(audit_path)
    if fault != "orphan":
        fixture_row = next(row for row in source["objects"] if row["id"] == "fixture")
        fixture_row["host"] = "tray"
    audit["rules"]["orphans"]["rows"][0]["probe"] = dict(kind="shared_services", providers={"tray": ["fixture"]})
    write(scene_path, source)
    audit["rules"]["scope_change"]["rows"][0]["probe"]["baseline"] = ref(scene_path)
    write(audit_path, audit)
    return native_diagnostic_regression(root, scene_path, audit_path, "orphans", expected)


def native_diagnostic_regression(root, scene_path, audit_path, rule, expected):
    folder = root / "gate"
    code = main(["gate", "--stage", "render", "--scene", str(scene_path), "--audit", str(audit_path),
                 "--out", str(folder)])
    report = read(folder / "model-check.json")
    check = report["checks"].get(rule, {})
    blockers = {blocker["rule"] for blocker in report["blockers"]}
    valid = (code == (0 if expected == PASS else 2) and check.get("status") == expected
             and blockers == (set() if expected == PASS else {rule}))
    return valid, {"gate": code, rule: check, "blockers": report["blockers"]}


def finish_seam_regression(root, fault, expected, *, build=finish_seam_fixture):
    fixture, approved, native = build(root, fault)
    scan_report = scan(Scene(fixture.scene), fixture.audit)
    code, approval, report = fixture.approve("view-a")
    check = report["checks"].get("finish_seams")
    valid = (
        report.get("allowed") == (code == 0)
        and report["checks"] == json.loads(json.dumps(scan_report["checks"]))
        and all(row["status"] == PASS for name, row in report["checks"].items() if name != "finish_seams")
    )
    if fault == "legacy":
        return valid and code == 0 and approval.is_file() and check is None, report
    if not isinstance(check, dict):
        return False, report
    if expected is None:
        valid = valid and code == 2 and not approval.exists() and check["status"] == UNKNOWN
        if fault == "pending-field":
            valid = valid and any("/tolerances/station_mm" in blocker["reason"] for blocker in report["blockers"])
    else:
        valid = valid and (check["geometry_status"], check["uv_status"]) == expected
        if expected == (PASS, PASS):
            bound = {item["path"]: item["sha256"] for item in read(approval)["evidence"]} if approval.is_file() else {}
            valid = valid and code == 0 and bound.get(str(approved.resolve())) == digest(approved)
            valid = valid and bound.get(str(native.resolve())) == digest(native)
            if fault == "approved-break":
                uv_row = next((row for row in check["rows"] if row["inspection_key"].endswith("/ceiling/uv")), {})
                valid = valid and uv_row.get("status") == PASS
                valid = valid and uv_row.get("metric", {}).get("phase_error_cycles", 1) < 1e-8
        else:
            valid = valid and code == 2 and not approval.exists()
            if FAIL in expected:
                metric, magnitude = ("station_delta_mm", 12) if fault == "geometry" else ("phase_error_cycles", 0.20)
                valid = valid and any(row["status"] == FAIL and abs(abs(row.get("metric", {}).get(metric, 0)) - magnitude) < 1e-6
                                      for row in check["rows"])
    if code == 2:
        valid = valid and {blocker["rule"] for blocker in report["blockers"]} == {"finish_seams"}
    return valid, {"gate": code, "finish_seams": check, "blockers": report["blockers"]}


def regressions_2b(root):
    cases = (
        ("Formal approval binds seam contract and native sidecar with non-1 Q normalized", "good", (PASS, PASS)),
        ("Solid floor groove offset by 12 mm blocks geometry only; UV passes", "geometry", (FAIL, PASS)),
        ("Aligned geometry with 0.20-cycle UV offset blocks UV only", "uv", (PASS, FAIL)),
        ("Approved break seam lips each pass independent phase", "approved-break", (PASS, PASS)),
        ("Confirmed object with pending fold tolerance field blocks", "pending-field", None),
        ("Declared finish seams missing native sidecar block", "missing-native", None),
        ("Native seam sidecar missing approved audit scope blocks", "missing-audit", None),
        ("Seam sidecar stale source model revision blocks", "stale-model", None),
        ("Seam sidecar stale approved layout revision blocks", "stale-layout", None),
        ("Seam sidecar file hash mismatch blocks", "sidecar-hash", None),
        ("Seam pair missing one surface blocks", "partial", None),
        ("Seam pair double-claiming one surface blocks", "duplicate", None),
        ("Textured witness point with zero Q blocks", "zero-q", None),
        ("Sidecar claiming seam edge detached from native geometry blocks", "detached-edge", None),
        ("Legacy job without finish seams continues passing under existing rules", "legacy", None),
    )
    return run_finish_seam_cases(root, cases, finish_seam_fixture)


def regressions_3b(root):
    cases = (
        ("Max evaluated triangles, native two-face adjacency, and active channel 2 pass gate", "good", (PASS, PASS)),
        ("Max floor groove solid offset by 12 mm blocks geometry only", "geometry", (FAIL, PASS)),
        ("Max ceiling effective UV shifted by 0.20 cycles blocks UV only", "uv", (PASS, FAIL)),
        ("Max sidecar falsifying edge evaluated vertices is rejected", "edge-topology", None),
        ("Max sidecar falsifying snapshot edge ID is rejected", "edge-id", None),
        ("Max groove detached from approved host parent chain blocks", "wrong-host", None),
        ("Max UV witness value must match effective corner interpolation", "fake-witness", (PASS, UNKNOWN)),
        ("Max channel 1 cannot masquerade as active channel 2", "wrong-channel", (PASS, UNKNOWN)),
        ("Max seam sidecar host version mismatch blocks", "wrong-version", None),
        ("Max seam sidecar evaluation context mismatch blocks", "wrong-context", None),
    )
    passed, failed = run_finish_seam_cases(root, cases, max_finish_seam_fixture)
    for fault, name in (
        ("good", "Split-panel impact identifies true neighbor boards and folds, bbox overlap stays candidate"),
        ("owner", "Split-panel impact rejects panel business key disagreeing with native instance"),
        ("edge", "Split-panel impact rejects nonexistent native seam lip edge"),
        ("pid", "Split-panel impact rejects spoofed Max snapshot edge ID"),
        ("target", "Split-panel impact rejects upgrading unowned bbox neighbor to panel"),
        ("stale-layout", "Split-panel impact rejects stale approved seam layout"),
    ):
        folder = root / ("panel-" + fault)
        folder.mkdir()
        try:
            valid, observed = panel_neighbor_regression(folder, fault)
        except Exception as error:
            valid, observed = False, {"exception": repr(error)}
        if valid:
            passed.append(name)
        else:
            failed.append({"case": name, "observed": observed})
    for execute, fault, expected, name in (
        (max_job_context_regression, "wrong-job-frame", "evaluation frame does not match formal job", "Max seam evidence from another frame cannot pass formal job"),
        (max_job_context_regression, "wrong-job-renderer", "evaluation renderer does not match formal job", "Max seam evidence must match formal job renderer"),
        (max_job_context_regression, "missing-job-context", "lacks native frame or actual renderer readback", "Max direct job missing evaluation parameters blocks"),
        (max_job_context_regression, "standalone-good", None, "Max Standalone with matching evaluation context passes approval"),
        (max_job_context_regression, "standalone-missing", "lacks native frame or actual renderer readback", "Max Standalone missing evaluation parameters blocks"),
        (aperture_regression, "good", PASS, "Door native clear opening, frame anchors, and full sweep pass"),
        (aperture_regression, "fixed-window", PASS, "Fixed window verifies clear opening and anchors from native faces"),
        (aperture_regression, "narrow", FAIL, "Insufficient aperture clear opening blocks gate"),
        (aperture_regression, "detached-point", UNKNOWN, "Aperture witness point off native face blocks"),
        (aperture_regression, "stale", UNKNOWN, "Stale aperture native evidence blocks"),
        (aperture_regression, "incomplete-sweep", UNKNOWN, "Incomplete door leaf sweep blocks"),
        (light_strip_regression, "good", PASS, "Two active strip segments form per-shelf coverage union"),
        (light_strip_regression, "gap", FAIL, "Two strip segments leaving unlit span gap fail"),
        (light_strip_regression, "wrong-direction", FAIL, "Strip light pointing upward fails"),
        (light_strip_regression, "missing", UNKNOWN, "Registered strip light missing from host export blocks"),
        (light_strip_regression, "unproven", UNKNOWN, "Strip light missing emission direction blocks"),
        (shared_service_regression, "good", PASS, "Shared cable tray retained for remaining active consumers"),
        (shared_service_regression, "orphan", FAIL, "Shared cable tray with zero active consumers fails"),
    ):
        folder = root / (execute.__name__ + "-" + fault)
        folder.mkdir()
        try:
            valid, observed = execute(folder, fault, expected)
        except Exception as error:
            valid, observed = False, {"exception": repr(error)}
        if valid:
            passed.append(name)
        else:
            failed.append({"case": name, "observed": observed})
    return passed, failed


def blender_fixture_mesh(source, member, surface, root, texture, fault):
    """Build the same groove as evaluated Blender polygons and their face corners."""
    from collections import Counter
    from math import pi
    from seam_checks import on_triangle

    instance = member["instance_path"]
    mesh = source["meshes"][instance]
    role = surface["role"]
    finish_faces = {member["edges"]["lip_a"][0]["face_pids"][0],
                    member["edges"]["lip_b"][0]["face_pids"][-1]}
    center = sum(member["edges"][lip][0]["points_mm"][0][0] for lip in ("lip_a", "lip_b")) / 2
    origin, station_axis = (surface["plane"][key] for key in ("origin_mm", "axis_t"))
    station_sign = -1 if role == "ceiling" else 1
    uv_layer = "Approved UV"
    route = ["Material Output", "Principled BSDF", "Witness Image"]
    location, rotation, scale = [0, 0, 0], [0, 0, 0], [1, 1, 1]
    uv_shift = 0.20 if role == "ceiling" and fault == "uv" else 0
    if role == "ceiling":
        route.append("Mapping")
        location, rotation, scale = [0.125 + uv_shift, 0.25, 0], [0, 0, pi / 2], [2, 0.5, 1]
    route.append("Approved UV Map")
    point_mapping = dict(location=location, rotation=rotation, scale=scale)
    record = struct.Struct("<qii18f")
    polygons, vertices, loops, exported = {}, {}, {}, []
    polygon_edge_counts = {}
    for polygon, (logical_face, visible, count, *positions) in enumerate(
            record.iter_unpack(Path(mesh["path"]).read_bytes())):
        if (visible, count) != (1, 2):
            raise ValueError("Invalid synthetic Blender groove topology")
        tri_ids = []
        polygon_edge_counts[polygon] = Counter()
        for offset in (0, 9):
            points = [list(positions[start:start+3]) for start in range(offset, offset + 9, 3)]
            raw_id = len(exported)
            tri_ids.append(raw_id)
            v_ids = [vertices.setdefault(tuple(point), len(vertices) + 1) for point in points]
            loop_ids = [loops.setdefault((polygon, idx), len(loops)) for idx in v_ids]
            polygon_edge_counts[polygon].update(
                tuple(sorted((a, b))) for a, b in zip(v_ids, v_ids[1:] + v_ids[:1]))
            material = "971" if logical_face in finish_faces else None
            tri = dict(face=polygon, triangle_pid=raw_id, xyz=points, vertex_ids=v_ids, loop_ids=loop_ids,
                       front=material, back=material, uv=[[91, 71], [92, 72], [93, 73]])
            if material and not (role == "ceiling" and fault == "unsupported-mapping"):
                planned_uv = [[(p[0] - center) / 100,
                               station_sign * sum((p[i] - origin[i]) * station_axis[i] for i in range(3)) / 100]
                              for p in points]
                source_uv = ([[(v - 0.25) / 2, -(u - 0.125) / 0.5] for u, v in planned_uv]
                             if role == "ceiling" else planned_uv)
                tri["finish_mapping"] = dict(uv_layer=uv_layer, node_path=route, texture_sha256=texture,
                                             source_uv=source_uv, point_mapping=point_mapping,
                                             uv=[[u + uv_shift, v] for u, v in planned_uv])
                if role == "ceiling" and fault == "fake-affine":
                    tri["finish_mapping"]["point_mapping"] = dict(point_mapping, scale=[3, 0.5, 1])
            exported.append(tri)
        polygons[logical_face] = (polygon, tri_ids)
    boundary = {pair for counts in polygon_edge_counts.values() for pair, hits in counts.items() if hits == 1}
    edge_ids = {pair: index for index, pair in enumerate(sorted(boundary), 1)}
    for tri in exported:
        pairs = [tuple(sorted((a, b))) for a, b in zip(tri["vertex_ids"], tri["vertex_ids"][1:] + tri["vertex_ids"][:1])]
        tri["edge_ids"] = [edge_ids[pair] if polygon_edge_counts[tri["face"]][pair] == 1 else None for pair in pairs]
    member["face_triangles"] = {str(polygon): ids for polygon, ids in polygons.values()}
    for edges in member["edges"].values():
        for edge in edges:
            edge["vertex_ids"] = [vertices[tuple(point)] for point in edge["points_mm"]]
            edge["pid"] = edge_ids[tuple(sorted(edge["vertex_ids"]))]
            edge["face_pids"] = [polygons[logical_face][0] for logical_face in edge["face_pids"]]
    for witness in member["witnesses"]:
        face, tri_ids = polygons[witness["face_pid"]]
        tri = next(index for index in tri_ids if on_triangle(witness["point_mm"], exported[index]["xyz"]))
        witness.update(face_pid=face, triangle_pid=tri, uv_layer=uv_layer, node_path=route,
                       mapping="explicit", uvq=[witness["uvq"][0] / 2, witness["uvq"][1] / 2, 1])
    if role == "wall" and fault == "duplicate-loop":
        exported[0]["loop_ids"][0] = exported[0]["loop_ids"][1]
    path = root / f"{role}.blender-triangles.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in exported), encoding="utf8")
    source["meshes"][instance] = ref(path, format="jsonl-triangles-v1", faces=len(polygons),
                                     visible_faces=len(polygons), triangles=len(exported))


def blender_finish_seam_fixture(root, fault):
    physical_fault = fault if fault in {"geometry", "uv", "legacy"} else "good"
    fixture, approved, native = finish_seam_fixture(root, physical_fault, adapter="blender-background")
    source, audit, doc = read(fixture.scene), read(fixture.audit), read(native)
    context = dict(scene="Scene", view_layer="ViewLayer", frame=1, subframe=0.0,
                   engine="CYCLES", depsgraph_mode="RENDER", render_equivalent=True)
    if fault in {"viewport-valid", "viewport-unproven"}:
        context.update(depsgraph_mode="VIEWPORT", render_equivalent=fault == "viewport-valid")
    if fault == "subframe":
        context["subframe"] = 0.25
    source.update(host_version="5.2.1", finish_seam_context=context)
    source["organization"]["host"] = "blender"
    doc.update(host="blender", version=source["host_version"], context=dict(context))
    surfaces = {surface["role"]: surface for surface in read(approved)["finish_layout"]["surfaces"]}
    for member in doc["rows"]:
        role = member["member_id"]
        blender_fixture_mesh(source, member, surfaces[role], root, digest(fixture.asset), fault)

    wall = next(member for member in doc["rows"] if member["member_id"] == "wall")
    ceiling = next(member for member in doc["rows"] if member["member_id"] == "ceiling")
    if fault == "wrong-edge":
        wall["edges"]["lip_a"][0]["pid"] += 100
    elif fault == "wrong-witness":
        ceiling["witnesses"][0]["uvq"][0] += 0.2
    elif fault == "wrong-layer":
        ceiling["witnesses"][0]["uv_layer"] = "Active but unused"
    elif fault == "sidecar-context":
        doc["context"]["frame"] = 2
    elif fault == "stale-layout":
        doc["layout_sha256"] = "0" * 64
    write(native, doc)
    if fault != "legacy":
        source["finish_seam_evidence"] = ref(native)
    else:
        source.pop("finish_seam_context")
    write(fixture.scene, source)
    audit["rules"]["scope_change"]["rows"][0]["probe"]["baseline"] = ref(fixture.scene)
    write(fixture.audit, audit)
    job_context = {
        "wrong-job-frame": ("frame", 2),
        "wrong-job-view-layer": ("view_layer", "Other layer"),
        "wrong-job-scene": ("scene", "Other scene"),
        "wrong-job-engine": ("engine", "BLENDER_EEVEE"),
    }
    if fault in job_context:
        field, value = job_context[fault]
        fixture.views["view-a"]["settings"][field] = value
    write(fixture.job, dict(read(fixture.job), scene=ref(fixture.scene), audit=ref(fixture.audit),
                            views=list(fixture.views.values())))
    fixture.record_exports()
    return fixture, approved, native


def blender_job_context_regression(root, fault):
    fixture, _, _ = blender_finish_seam_fixture(root, fault)
    scan_report = scan(Scene(fixture.scene), fixture.audit)
    code, approval, report = fixture.approve("view-a")
    seam_result = scan_report["checks"]["finish_seams"]
    reasons = [
        row["reason"] for row in report["blockers"]
        if row["rule"] == "gate"
    ]
    valid = (code == 2 and not approval.exists() and seam_result["geometry_status"] == PASS
             and seam_result["uv_status"] == PASS and report["checks"]["finish_seams"] == seam_result
             and len(reasons) == 1 and len(report["blockers"]) == 1)
    return valid, {"gate": code, "checks": report["checks"], "blockers": report["blockers"]}


def regressions_3c(root):
    cases = (
        ("Blender evaluated face-corner UVs and active XYZ Mapping pass formal gate", "good", (PASS, PASS)),
        ("Blender evaluated floor groove offset 12 mm blocks geometry only", "geometry", (FAIL, PASS)),
        ("Blender active node shifted 0.20 cycles blocks UV only", "uv", (PASS, FAIL)),
        ("Blender legacy job without finish seams passes formal gate", "legacy", None),
        ("Blender spoofed native edge ID blocks", "wrong-edge", None),
        ("Blender duplicate evaluated loop IDs rejected as native evidence", "duplicate-loop", None),
        ("Blender UV witness numbers must match active face-corner interpolation", "wrong-witness", (PASS, UNKNOWN)),
        ("Blender active UV layer cannot substitute shader node UV layer", "wrong-layer", (PASS, UNKNOWN)),
        ("Blender Mapping parameters disagreeing with face-corner readback block", "fake-affine", (PASS, UNKNOWN)),
        ("Blender unresolved shader node mapping blocks UV only", "unsupported-mapping", (PASS, UNKNOWN)),
        ("Blender cold-reopen sidecar context mismatch blocks", "sidecar-context", None),
        ("Blender same-model stale approved seam layout blocks", "stale-layout", None),
        ("Blender viewport depsgraph with proven render equivalence passes gate", "viewport-valid", (PASS, PASS)),
    )
    passed, failed = run_finish_seam_cases(root, cases, blender_finish_seam_fixture)
    for fault, name in (
        ("wrong-job-frame", "Blender seam evidence cannot substitute another formal job frame"),
        ("wrong-job-view-layer", "Blender formal job must match seam evaluated view layer"),
        ("wrong-job-scene", "Blender formal job must match seam evaluated scene"),
        ("wrong-job-engine", "Blender formal job must match seam evaluated engine"),
        ("viewport-unproven", "Blender viewport readback without proven render equivalence blocks"),
        ("subframe", "Blender subframe evaluation evidence cannot pass integer-frame job"),
    ):
        folder = root / fault
        folder.mkdir()
        try:
            valid, observed = blender_job_context_regression(folder, fault)
        except Exception as error:
            valid, observed = False, {"exception": repr(error)}
        if valid:
            passed.append(name)
        else:
            failed.append({"case": name, "observed": observed})
    return passed, failed


def run_finish_seam_cases(root, cases, build):
    passed, failed = [], []
    for index, (name, fault, expected) in enumerate(cases, 1):
        folder = root / str(index)
        folder.mkdir()
        try:
            result, observed = finish_seam_regression(folder, fault, expected, build=build)
        except Exception as error:
            result, observed = False, {"exception": repr(error)}
        if result:
            passed.append(name)
        else:
            failed.append({"case": name, "observed": observed})
    return passed, failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--regressions-1a", action="store_true")
    mode.add_argument("--regressions-1b", action="store_true")
    mode.add_argument("--regressions-1b-hosts", action="store_true")
    mode.add_argument("--regressions-2b", action="store_true")
    mode.add_argument("--regressions-3b", action="store_true")
    mode.add_argument("--regressions-3c", action="store_true")
    args = parser.parse_args()
    selective = any(vars(args).values())
    with tempfile.TemporaryDirectory(prefix="dcc-preflight-") as tmp:
        root = Path(tmp)
        got, failed = [], []
        if not selective:
            got.extend(suite(root))
        for enabled, name, execute in (
            (not selective or args.regressions_1a, "regressions-1a", regressions_1a),
            (not selective or args.regressions_1b, "regressions-1b", regressions_1b),
            (not selective or args.regressions_1b_hosts, "regressions-1b-hosts", regressions_1b_hosts),
            (not selective or args.regressions_2b, "regressions-2b", regressions_2b),
            (not selective or args.regressions_3b, "regressions-3b", regressions_3b),
            (not selective or args.regressions_3c, "regressions-3c", regressions_3c),
        ):
            if enabled:
                regression_root = root / name
                regression_root.mkdir()
                extra, failures = execute(regression_root)
                got.extend(extra)
                failed.extend(failures)
    print(json.dumps({"passed": len(got), "failed": len(failed), "cases": got, "failures": failed}, ensure_ascii=False))
    sys.exit(bool(failed))
