"""Calculate impact, freeze dispositions, then reconcile against the reopened model.

For SU reorganization, actions.identity holds project_id and optional legacy
rows (uid, sub_id, business_id and/or record_id). record_id uses a hash-pinned
formal registry. Native paths remain the command interface. The ledger records
authorized old-to-new paths and the native sidecar components that changed.
"""
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from evidence import Files, Scene, bounds, digest, keys, num, read, resolve, vec

def canonical(v):
    return json.dumps(v,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()

SU_FINGERPRINT_PROFILE = "su-face-evidence/2"
ORGANIZATION_KEYS = {"parent", "name", "assembly_id", "mesh", "tag", "definition"}
ORGANIZATION_OPS = {"reparent", "rename", "regroup", "set_tag", "make_unique"}


def _is_su(scene):
    return str(scene.data["host"]).lower().split(" ", 1)[0] in ("su", "sketchup")


def _needs_su_evidence(scene):
    return _is_su(scene) and any(
        mesh.get("format") == "skp-mesh-v1" for mesh in scene.meshes.values()
    )


def _material_fingerprints(scene):
    result = {}
    for material in scene.data.get("materials", []):
        stable = dict(material)
        if isinstance(material.get("textures"), list):
            stable["textures"] = [
                {key: value for key, value in tex.items() if key != "path" or not tex.get("sha256")}
                for tex in material["textures"]
            ]
        result[str(material["id"])] = hashlib.sha256(canonical(stable)).hexdigest()
    return result


def _object_fingerprint(scene, obj, materials, relocated):
    data = {key: value for key, value in obj.items() if key not in ("selected", "selection")}
    if vec(data.get("world"), 16):
        data["world"] = [
            round(float(value), 5 if i in (3, 7, 11) else 9) or 0.0
            for i, value in enumerate(data["world"])
        ]
    if bounds(data.get("bounds_mm")):
        data["bounds_mm"] = [[round(float(value), 5) or 0.0 for value in side]
                             for side in data["bounds_mm"]]
    for key in ("id", "parent", "host", "rest_on", "companions"):
        value = data.get(key)
        if isinstance(value, str):
            data[key] = relocated.get(value, value)
        elif isinstance(value, list):
            data[key] = [relocated.get(item, item) if isinstance(item, str) else item for item in value]
    mesh = scene.meshes.get(str(obj.get("mesh")), {})
    data["_mesh_sha"] = mesh.get("sha256")
    data["_materials"] = [materials.get(str(material)) for material in obj.get("materials") or []]
    face_evidence = scene.su_face_fingerprints(obj)
    if face_evidence:
        data["_su_faces"] = face_evidence
    if _is_su(scene):
        node = scene.data.get("organization", {}).get("nodes", {}).get(obj["id"], {})
        identity = {key: node[key] for key in ("uid", "sub_id", "business_id", "business_sub_id") if key in node}
        if identity:
            data["_su_identity"] = identity
    return hashlib.sha256(canonical(data)).hexdigest()


def fingerprints(scene, relocated=None):
    relocated = relocated or {}
    materials = _material_fingerprints(scene)
    return {relocated.get(uid, uid): _object_fingerprint(scene, obj, materials, relocated)
            for uid, obj in scene.objects.items()}


def fingerprint(scene, obj):
    return _object_fingerprint(scene, obj, _material_fingerprints(scene), {})


def changed(before, after):
    plan = getattr(after, "change_plan", None)
    if plan and plan["before_sha256"] == before.sha:
        if digest(before.path) != plan["scene_sha256"]:
            raise ValueError("Out-of-scope baseline disagrees with approved plan scene")
        roots, paths = _current_paths(after, plan)
        delta = different(fingerprints(before), fingerprints(after, {v: k for k, v in paths.items()}))
        return {paths.get(uid, uid) for uid in delta | roots.keys()}
    return different(fingerprints(before), fingerprints(after))


def different(left,right):
    return {k for k in left.keys()|right.keys() if left.get(k)!=right.get(k)}

def relation_ids(ob,name):
    v=ob.get(name)
    if isinstance(v,str):return {v}
    if isinstance(v,list):return set(x for x in v if isinstance(x,str))
    return set()

def _native_panel_edge(scene, edge, transform, triangle_cache, host):
    from geometry_checks import cross, dot, mesh_triangles, xyz
    from seam_checks import MESH_EPS_MM, norm, read_max_triangles, sub

    path = edge["instance_path"]
    obj = scene.objects[path]
    points = edge["points_mm"]
    faces = edge["face_pids"]
    if (not obj["visible"] or obj.get("mesh") is None or type(edge["pid"]) is not int
            or edge["pid"] <= 0 or not isinstance(points, list) or len(points) != 2
            or not all(vec(point, 3) for point in points)
            or norm(sub(*points)) <= MESH_EPS_MM
            or not isinstance(faces, list) or len(faces) not in (1, 2)
            or any(type(face) is not int or face < 0 for face in faces)
            or len(set(faces)) != len(faces)):
        raise ValueError("Separate panel lacks valid native seam lip or adjacent faces")
    if host == "max":
        if path not in triangle_cache:
            triangle_cache[path] = read_max_triangles(scene, obj, transform)
        triangles, vertices, incidence, edge_ids = triangle_cache[path]
        ids = edge.get("vertex_ids")
        if (not isinstance(ids, list) or len(ids) != 2 or ids[0] == ids[1]
                or any(type(uid) is not int or uid not in vertices for uid in ids)):
            raise ValueError("Max separate panel seam lip lacks evaluated vertices")
        pair = tuple(sorted(ids))
        if (edge_ids.get(pair) != edge["pid"] or incidence.get(pair) != set(faces)
                or any(norm(sub(vertices[uid], point)) > MESH_EPS_MM for uid, point in zip(ids, points))):
            raise ValueError("Max separate panel seam lip ID, endpoints, or adjacent faces mismatch")
        matching = [(face, triangles[face][0]) for face in faces]
    else:
        if path not in triangle_cache:
            triangle_cache[path] = [(face, tuple(xyz(transform, list(point)) for point in tri))
                                    for face, tri in mesh_triangles(scene, obj)]
        matching = triangle_cache[path]
    normals = defaultdict(list)
    for face, tri in matching:
        for index, a in enumerate(tri):
            b = tri[(index + 1) % 3]
            if any(norm(sub(a, p)) <= MESH_EPS_MM and norm(sub(b, q)) <= MESH_EPS_MM
                   for p, q in (points, points[::-1])):
                normal = cross(sub(tri[1], tri[0]), sub(tri[2], tri[0]))
                if norm(normal) <= 1e-10:
                    raise ValueError("Separate panel seam lip references degenerate adjacent face")
                normals[face].append(normal)
    if set(normals) != set(faces) or any(len(values) != 1 for values in normals.values()):
        raise ValueError("Separate panel seam lip disagrees with native adjacent face boundaries")
    if len(faces) == 2:
        a, b = (normals[face][0] for face in faces)
        if abs(dot(a, b)) >= norm(a) * norm(b) * (1 - 1e-8):
            raise ValueError("Separate panel seam lip cannot use a coplanar triangulation diagonal")


def _approved_seam_neighbors(scene, audit, seam_keys, targets):
    from seam_checks import approval, inspect_member, read_scope, stable_key, unique

    _, surfaces, seams, members, _, observed, evidence, transform, source = read_scope(scene, audit)
    requested = {tuple(key) for key in seam_keys}
    if len(requested) != len(seam_keys) or not requested <= seams.keys():
        raise ValueError("Finish-seam IDs duplicated or outside same-revision approved scope")
    nodes = scene.data.get("organization", {}).get("nodes", {})
    instances = defaultdict(list)
    for path, obj in scene.objects.items():
        identity = nodes.get(path, obj)
        if identity.get("uid") and identity.get("sub_id"):
            instances[stable_key(identity)].append(path)

    def belongs(path, host):
        for _ in range(len(scene.objects)):
            if path == host:
                return True
            path = scene.objects[path].get("parent")
            if path is None:
                break
        return False

    proofs = []
    for key in sorted(requested):
        seam, planned = seams[key], members[key]
        approval(seam, evidence, {"members", "pairs", "zone_ref"})
        owners, roles, member_proofs = {}, {}, []
        geometry_cache, panel_cache = {}, {}
        for member_id, design in planned.items():
            surface = surfaces[stable_key(design["surface_ref"])]
            approval(surface, evidence, {"host_ref", "role"})
            roles[member_id] = surface["role"]
            paths = instances[stable_key(surface["host_ref"])]
            if len(paths) != 1:
                raise ValueError("Approved finish-seam host absent or has duplicate native ID")
            native = observed[(*key, member_id)]
            if "panel_edges" not in native:
                inspect_member(scene, surface, design, native, instances, transform, geometry_cache,
                               source.get("host", "su"))
                owners[member_id] = {native["instance_path"]}
                member_proofs.append({"member_id": member_id, "instance_path": native["instance_path"],
                                      "edges": native["edges"]})
                continue
            panels = unique(native["panel_edges"], lambda row: row["role"], "separate panel seam edge")
            if set(panels) != {"lip_a", "lip_b"}:
                raise ValueError("Native split-panel evidence must include both seam lips")
            paths_found = set()
            for row in panels.values():
                path = row["instance_path"]
                if instances[stable_key(row["owner_ref"])] != [path] or not belongs(path, paths[0]):
                    raise ValueError("Separate panel ID duplicated or does not belong to approved finish host")
                _native_panel_edge(scene, row, transform, panel_cache, source.get("host", "su"))
                paths_found.add(path)
            if len(paths_found) != 2:
                raise ValueError("Both seam lips must belong to distinct managed panels")
            owners[member_id] = paths_found
            member_proofs.append({"member_id": member_id, "panel_edges": list(panels.values())})

        pair_rows = keys(seam["pairs"])
        pairs = [sorted((row["a_member_id"], row["b_member_id"])) for row in pair_rows.values()]
        role_pairs = {frozenset(roles[mid] for mid in pair) for pair in pairs}
        if (len(roles) != 3 or len(pairs) != 2
                or role_pairs != {frozenset(("wall", "floor")), frozenset(("wall", "ceiling"))}):
            raise ValueError("Approved finish seam lacks wall-floor or wall-ceiling fold pairs")
        group = set().union(*owners.values())
        matched_targets = group.intersection(targets)
        if not matched_targets:
            raise ValueError("Specified target does not belong to verified native panels of approved finish seam")
        proofs.append({"seam_ref": {"uid": key[0], "sub_id": key[1]}, "source": source,
                       "targets": sorted(matched_targets), "objects": sorted(group), "pairs": pairs,
                       "members": member_proofs})
    return proofs


def impact(scene,targets,relations=None,proposed=None,*,audit=None,seams=None):
    if not targets or not set(targets).issubset(scene.objects):raise ValueError("Target objects missing")
    next_state=read(proposed).get("objects",{}) if proposed else {}
    if not set(next_state).issubset(targets):raise ValueError("Proposed movement scope exceeds targets")
    objs={k:dict(v) for k,v in scene.objects.items()}
    if relations is not None:
        reg=read(relations);files=Files(Path(relations).resolve().parent)
        if reg.get("model_sha256")!=scene.sha:raise ValueError("Assembly relations belong to another model revision")
        files.check(reg["source"])
        for uid,row in reg.get("objects",{}).items():
            if uid not in objs:raise ValueError("Assembly relations contain unknown instance")
            for k in ("assembly_id","host","rest_on","companions","role"):
                if k in row:objs[uid][k]=row[k]
    path=Path(__file__).resolve().parents[2]/"dcc-modeling-control/references/coupling-rules.json"
    role_rules={r["role"]:r for r in read(path).get("rules",[])} if path.is_file() else {}
    items={}
    def record(uid,why):
        e=items.setdefault(uid,{"object":uid,"name":objs[uid].get("name"),"reasons":[]})
        if why not in e["reasons"]:e["reasons"].append(why)
    explicit={}
    for uid,o in objs.items():
        links=set().union(*(relation_ids(o,k) for k in ("host","rest_on","companions")))
        explicit[uid]=links
    for target in targets:
        a=objs[target];record(target,"target")
        regions=[("old",a.get("bounds_mm"))]
        for label,box in next_state.get(target,{}).items():
            if label not in ("bounds_mm","swept_bounds_mm") or not bounds(box):
                raise ValueError("Invalid proposed bounds or swept envelope")
            regions.append((label,box))
        children=[target];descendants=set()
        by_parent={}
        for uid,b in objs.items():by_parent.setdefault(b.get("parent"),[]).append(uid)
        while children:
            for child in by_parent.get(children.pop(),[]):
                if child not in descendants:
                    descendants.add(child);children.append(child)
        for uid,b in objs.items():
            if uid==target:continue
            if uid in explicit[target] or target in explicit[uid]:record(uid,"registered:"+target)
            if a.get("assembly_id") and a.get("assembly_id")==b.get("assembly_id"):record(uid,"assembly:"+target)
            if uid in descendants:record(uid,"native_child:"+target)
            if b.get("mesh") is None or not bounds(b.get("bounds_mm")) or not bounds(a.get("bounds_mm")):continue
            if not b["visible"] and uid not in explicit[target]:continue
            bb=b["bounds_mm"]
            for label,aa in regions:
                if not bounds(aa):continue
                dist=[max(aa[0][k]-bb[1][k],bb[0][k]-aa[1][k],0) for k in range(3)]
                if max(dist)<=3:record(uid,label+"_bbox_candidate:"+target)
                role=role_rules.get(a.get("role"),{})
                if b.get("role") in role.get("dependent_roles",[]) and max(dist[:2])<=3:
                    record(uid,label+"_coupling_projection:"+target)
    seam_proofs = _approved_seam_neighbors(scene, audit, seams, targets) if seams else []
    for proof in seam_proofs:
        ref = proof["seam_ref"]
        reason = f'approved_seam:{ref["uid"]}/{ref["sub_id"]}'
        for uid in proof["objects"]:
            record(uid, reason)
    report = {"schema":"dcc-impact/1","model_sha256":scene.sha,"scene_sha256":digest(scene.path),
              "coupling_rules_sha256":digest(path) if path.exists() else None,
              "proposed_sha256":digest(proposed) if proposed else None,
              "targets":sorted(set(targets)), "objects":sorted(items.values(),key=lambda v:v["object"])}
    if seam_proofs:
        report["seam_neighbors"] = seam_proofs
        report["audit_path"] = str(audit.path)
        report["audit_sha256"] = audit.sha
    return report

ACTIONS={"follow","reseat","remove","add","keep"}
MUTATION_KEYS={"world","bounds_mm","materials","mesh","host","rest_on","companions","enabled","visible","assembly_id","role","name","parent","source_part","source_assembly","definition_name"}

def _identity_key(row):
    uid, sub_id = row.get("uid"), row.get("sub_id")
    if all(isinstance(value, str) and value.strip() for value in (uid, sub_id)):
        return uid, sub_id
    return None


def _identity_index(scene, legacy, registered=None):
    registered = registered or {}
    by_path = {}
    by_key = {}
    nodes = scene.data.get("organization", {}).get("nodes", {})
    for path, node in nodes.items():
        if path not in scene.objects:
            continue
        key = _identity_key(node)
        native = scene.objects[path].get("native") or {}
        for other in (legacy.get(node.get("business_id")), legacy.get(native.get("business_id")), registered.get(path)):
            if other is None:
                continue
            if key is not None and key != other:
                raise ValueError("Stable identity conflicts with approved mapping: " + path)
            key = other
        if key is not None:
            by_path[path] = key
            by_key.setdefault(key, []).append(path)
    return by_path, by_key


def _plan_identity(scene, configuration, files, actions):
    moving = [action["object"] for action in actions if _changes_parent(action)]
    if configuration is None:
        if moving and _is_su(scene):
            raise ValueError("Managed SU reorganization lacks project identity and approved composite key mapping")
        return {}
    if not _is_su(scene):
        raise ValueError("Native composite key mapping currently supports SU only")
    project = configuration["project_id"]
    if not isinstance(project, str) or not project.strip():
        raise ValueError("Identity mapping lacks project_id")
    legacy, registered = {}, {}
    registry = {}
    if "registry" in configuration:
        path = files.check(configuration["registry"])
        document = files.document(path)
        if (document.get("schemaVersion") != 1 or
                resolve(path.parent, document["scenePath"]) != scene.model or
                (document.get("model_sha256") is not None and document["model_sha256"] != scene.sha)):
            raise ValueError("Legacy registry does not match current baseline scene")
        registry = keys(document["records"])
    seen_records = set()
    for row in configuration.get("legacy", []):
        key = _identity_key(row)
        alias, record_id = row.get("business_id"), row.get("record_id")
        if key is None or not (alias or record_id):
            raise ValueError("Legacy identity mapping lacks composite key or source")
        if alias is not None:
            if not isinstance(alias, str) or not alias.strip() or alias in legacy:
                raise ValueError("Legacy business_id missing or duplicated")
            legacy[alias] = key
        if record_id is not None:
            record = registry.get(record_id)
            native_path = (record or {}).get("native", {}).get("instancePath")
            if record_id in seen_records or native_path not in scene.objects or native_path in registered:
                raise ValueError("Legacy record_id missing, duplicated, or unlocatable: " + str(record_id))
            seen_records.add(record_id)
            registered[native_path] = key
            if alias is not None:
                node = scene.data.get("organization", {}).get("nodes", {}).get(native_path, {})
                legacy_attrs = scene.objects[native_path].get("native") or {}
                if alias not in (node.get("business_id"), legacy_attrs.get("business_id")) and _identity_key(node) != key:
                    raise ValueError("Legacy registry path and native business_id disagree: " + native_path)
    by_path, by_key = _identity_index(scene, legacy, registered)
    subjects = {action["object"] for action in actions}
    baseline = {}
    for path in sorted(subjects & by_path.keys()):
        key = by_path[path]
        if len(by_key[key]) != 1:
            raise ValueError("Managed composite key maps to multiple baseline instances: " + str(key))
        baseline[path] = key
    if set(moving) - baseline.keys():
        raise ValueError("SU reorganized object lacks verifiable composite key: " + ", ".join(sorted(set(moving) - baseline.keys())))
    return {"project_id": project, "legacy": legacy, "baseline": baseline}


def requires_organization(batch):
    if batch.get("requires_organization") is True:
        return True
    return any(
        action["action"] in ("add", "remove") or (
            action["action"] != "keep" and (
                ORGANIZATION_KEYS & action.get("expect", {}).keys() or
                (action.get("host_op") or {}).get("kind") in ORGANIZATION_OPS
            )
        ) for action in batch["actions"]
    )


def _changes_parent(action):
    return action["action"] in ("follow", "reseat") and "parent" in action.get("expect", {})


def _current_paths(scene, batch):
    """Re-key only authorized SU moves and unchanged relative descendant paths."""
    identity = batch.get("identity")
    if not identity:
        return {}, {}
    baseline = batch["baseline_fingerprints"]
    keys_by_path = {path: tuple(key) for path, key in identity["baseline"].items()}
    legacy = {alias: tuple(key) for alias, key in identity["legacy"].items()}
    _, by_key = _identity_index(scene, legacy)
    actions = {action["object"]: action for action in batch["actions"]}
    roots, current = {}, {}
    for old, key in keys_by_path.items():
        matches = by_key.get(key, [])
        action = actions[old]
        if action["action"] == "remove":
            if matches:
                raise ValueError("Composite key scheduled for removal still exists: " + old)
            continue
        if len(matches) != 1:
            raise ValueError("Managed composite key not uniquely read back: " + old)
        new = current[old] = matches[0]
        if new != old and _changes_parent(action):
            if old in scene.objects or new in baseline or old.rsplit("/", 1)[-1] != new.rsplit("/", 1)[-1]:
                raise ValueError("Native path reorganization collided or rebound child: " + old)
            roots[old] = new

    ordered = sorted(roots, key=len, reverse=True)

    def relocate(path):
        for root in ordered:
            if path == root or path.startswith(root + "/"):
                return roots[root] + path[len(root):]
        return path

    def destination(old):
        value = actions[old]["expect"]["parent"]
        return relocate(value) if value is not None else None

    for old, new in roots.items():
        if scene.objects[new].get("parent") != destination(old):
            raise ValueError("Reorganized object parent disagrees with approved plan: " + new)
    for old, new in current.items():
        if new != relocate(old):
            raise ValueError("Managed composite key moved to unapproved native path: " + old)

    paths = {}
    claimed = set()
    for old in baseline:
        new = relocate(old)
        if new == old or new not in scene.objects:
            continue
        if new in baseline or old in scene.objects or new in claimed:
            raise ValueError("Old and new paths cannot reconcile uniquely: " + old)
        paths[old] = new
        claimed.add(new)
    return roots, paths


def make_plan(scene,ipath,apath,previous=None):
    imp=read(ipath);a=read(apath);files=Files(Path(apath).resolve().parent)
    if imp.get("model_sha256")!=scene.sha or imp.get("scene_sha256")!=digest(scene.path):
        raise ValueError("Impact analysis is stale")
    if imp.get("seam_neighbors"):
        files.check({"path": imp["audit_path"], "sha256": imp["audit_sha256"]})
        for row in imp["seam_neighbors"]:
            source = row["source"]
            files.check(source)
            files.check({"path": source["layout_path"], "sha256": source["layout_sha256"]})
    if a.get("model_sha256") not in (None,scene.sha):raise ValueError("Action list is stale")
    actions=keys(a.get("actions"))
    subjects=set();impact_ids={x["object"] for x in imp["objects"]}
    prev=read(previous) if previous else None
    if prev and (prev.get("model_sha256")!=scene.sha or prev.get("schema")!="dcc-ledger/1"):
        raise ValueError("Previous ledger disagrees with current baseline")
    iteration=prev["iteration"]+1 if prev else 1
    counts=dict(prev.get("attempts",{})) if prev else {}
    attempted={}
    for aid,item in actions.items():
        uid=item.get("object");action=item.get("action")
        if not isinstance(uid,str) or uid in subjects or action not in ACTIONS or not str(item.get("reason","")).strip():
            raise ValueError("Action, object, or reason missing or duplicated")
        if action=="add":
            if uid in scene.objects:raise ValueError("New ID already exists: "+uid)
        elif uid not in impact_ids:raise ValueError("Action object not in frozen impact list: "+uid)
        files.check(item["source"]);subjects.add(uid)
        expect=item.get("expect",{})
        if action in ("follow","reseat","add") and (not expect or not set(expect).issubset(MUTATION_KEYS)):
            raise ValueError("Missing independent expectation for pose, material, or added state")
        if action in ("follow","reseat") and all(scene.objects[uid].get(k)==v for k,v in expect.items()):
            raise ValueError("Expected target value already matches baseline; cannot record as edit")
        risk=item.get("priority","P0")
        for issue in item.get("issues") or [aid]:
            if action!="keep":
                attempted[issue]=min(attempted.get(issue,2),1 if risk=="P2" else 2)
    for issue,limit in attempted.items():
        counts[issue]=counts.get(issue,0)+1
        if counts[issue]>limit:raise ValueError("Repair retry budget exhausted for issue: "+issue)
    if not actions or not impact_ids.issubset(subjects):
        raise ValueError("Action list empty or impact list has unhandled objects")
    batch = {"schema": "dcc-batch/1", "before_sha256": scene.sha, "scene_sha256": digest(scene.path),
             "impact_sha256": digest(ipath), "actions_sha256": digest(apath), "actions": list(actions.values()),
             "planned": len(actions), "iteration": iteration, "previous_ledger_sha256": digest(previous) if previous else None,
             "attempts": counts, "baseline_fingerprints": fingerprints(scene), "targets": imp["targets"]}
    if a.get("requires_organization") is True:
        batch["requires_organization"] = True
    identity = _plan_identity(scene, a.get("identity"), files, batch["actions"])
    if identity:
        batch["identity"] = identity
    if _needs_su_evidence(scene):
        batch["fingerprint_profile"] = SU_FINGERPRINT_PROFILE
        batch["baseline_face_fingerprints"] = {
            path: scene.su_face_fingerprints(obj) for path, obj in scene.objects.items()
            if obj.get("mesh") is not None
        }
    return batch

def equal(a,b):
    if num(a) and num(b):return abs(a-b)<=1e-6
    if isinstance(a,list) and isinstance(b,list):return len(a)==len(b) and all(equal(v,w) for v,w in zip(a,b))
    return a==b

def reconcile(scene, bpath, rpath, *, bound_plan=False):
    batch, rec = read(bpath), read(rpath)
    batch_sha = digest(bpath)
    if (batch.get("schema") != "dcc-batch/1" or rec.get("before_sha256") != batch["before_sha256"]
            or rec.get("model_sha256") != scene.sha):
        raise ValueError("Before/after model receipt disagrees with actual files")
    profile = batch.get("fingerprint_profile")
    if profile != (SU_FINGERPRINT_PROFILE if _needs_su_evidence(scene) else None):
        raise ValueError("Incompatible batch fingerprint profile; rebuild baseline from current native readback")
    if (bound_plan or profile or batch.get("identity") or "batch_sha256" in rec) and rec.get("batch_sha256") != batch_sha:
        raise ValueError("Native execution receipt disagrees with approved batch SHA")

    receipt, plan = keys(rec["actions"]), keys(batch["actions"])
    if not set(receipt).issubset(plan) or len(plan) != batch["planned"]:
        raise ValueError("Receipt contains unplanned rows or planned count changed")
    roots, paths = _current_paths(scene, batch)
    before = batch["baseline_fingerprints"]
    actual = fingerprints(scene, {new: old for old, new in paths.items()})
    diff = different(before, actual) | roots.keys()
    allowed = {item["object"] for item in plan.values() if item["action"] not in ("keep", "add")}
    added = set()
    rows = []
    for aid, item in plan.items():
        uid, action = item["object"], item["action"]
        observed = receipt.get(aid, {})
        applied = observed.get("applied") is True and observed.get("object") == uid and bool(observed.get("method"))
        actual_id = paths.get(uid, uid)
        result_id = observed.get("result_object", actual_id)
        if action == "add":
            actual_id = result_id
            if applied:
                if actual_id in before or actual_id in added or actual_id not in actual:
                    applied = False
                else:
                    added.add(actual_id)
                    allowed.add(actual_id)
        elif result_id != actual_id:
            applied = False
        state = "OPEN"
        if applied:
            state = "FIXED_PENDING_REVIEW"
            if action == "remove":
                verified = uid in before and uid not in actual
            elif action == "keep":
                verified = uid in before and uid not in diff
            else:
                expected = item["expect"]
                if "parent" in expected and expected["parent"] in paths:
                    expected = dict(expected, parent=paths[expected["parent"]])
                verified = actual_id in scene.objects and (actual_id if action == "add" else uid) in diff and all(
                    equal(scene.objects[actual_id].get(key), value) for key, value in expected.items()
                )
            if verified:
                state = "FIXED_VERIFIED"
        rows.append({"id": aid, "object": uid, "result_object": actual_id, "action": action,
                     "state": state, "applied": applied, "issues": item.get("issues", []),
                     "position_mm": scene.objects.get(actual_id, {}).get("bounds_mm")})
    applied = sum(row["applied"] and row["action"] != "keep" for row in rows)
    verified = sum(row["state"] == "FIXED_VERIFIED" for row in rows)
    result = {"schema": "dcc-ledger/1", "model_sha256": scene.sha, "batch_sha256": batch_sha,
              "receipt_sha256": digest(rpath), "batch": str(Path(bpath).resolve()), "receipt": str(Path(rpath).resolve()),
              "before_sha256": batch["before_sha256"], "iteration": batch["iteration"], "attempts": batch["attempts"],
              "counts": {"planned": len(rows), "applied": applied, "verified": verified,
                         "unfinished": len(rows)-verified,
                         "kept_verified": sum(row["action"] == "keep" and row["state"] == "FIXED_VERIFIED" for row in rows)},
              "unauthorized": sorted(paths.get(uid, uid) for uid in diff - allowed), "rows": rows}
    if batch.get("identity"):
        result["identity_moves"] = [
            {"project_id": batch["identity"]["project_id"], "key": batch["identity"]["baseline"][old],
             "before_path": old, "path": new}
            for old, new in sorted(roots.items())
        ]
    if profile:
        sidecars = {}
        for old, baseline in batch["baseline_face_fingerprints"].items():
            current_id = paths.get(old, old)
            if current_id in scene.objects:
                current = scene.su_face_fingerprints(scene.objects[current_id])
                modified = sorted(field for field in current.keys() | baseline.keys()
                                  if current.get(field) != baseline.get(field))
                if modified:
                    sidecars[current_id] = modified
        result["sidecar_changes"] = sidecars
    return result
