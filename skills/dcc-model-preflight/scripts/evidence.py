"""File binding, checked quantities and exact coverage for native model preflight."""
import hashlib
import json
import math
import os
import struct
import tempfile
from pathlib import Path

RULES = {
    "support": "Floating", "clash": "Wall or Solid Clash", "finish": "Continuous Surface Finish",
    "material": "Missing Material or Texture", "coplanar": "Coplanar Overlap", "duplicate": "Duplicate Coincident Objects",
    "scale": "Door/Table/Chair/Aisle Scale", "direction": "Texture & Object Orientation", "outside": "Non-Exterior Out-of-Bounds",
    "placement": "Post-Edit Reseating", "orphans": "Orphan Cable Trays & Hangers", "shelf_light": "Per-Shelf Display Strip Lighting",
    "scope_change": "Unauthorized Out-of-Scope Changes",
}
PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNCHECKED"
SU_FACE_BINDINGS = "little-endian int64 face/front/back persistent IDs (0 inherits); int32 visible"
SU_FACE_UVQ = "jsonl-native-face-three-point-uvq"
SU_FACE_BINDING = struct.Struct("<qqqi")
SU_MESH_FACE = struct.Struct("<qii")
SU_XYZ_DECIMALS = 5
SU_UV_DECIMALS = 7
SU_UVQ_Q_EPS = 1e-12
LOCAL_REUSE_SCHEMA = "dcc-local-evidence-reuse/1"
LOCAL_REUSE_RULES = frozenset({"support", "clash", "coplanar", "scale", "placement"})


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf8") as stream:
        stream.write(content)
        name = stream.name
    os.replace(name, path)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def resolve(root, path):
    return (root / Path(path)).resolve()


def num(value):
    return type(value) in (int, float) and math.isfinite(value)


def vec(v, n):
    return isinstance(v, list) and len(v) == n and all(num(i) for i in v)


def _quantize(value, decimals):
    rounded = round(float(value), decimals)
    return 0.0 if rounded == 0.0 else rounded


def _canonical_su_uv(positions, uvq, face):
    if not uvq or len(positions) != len(uvq):
        raise ValueError(f"Textured face lacks usable absolute UVQ: {face}")
    samples = []
    for pos, point in zip(positions, uvq):
        u, v, q = point
        if abs(q) <= SU_UVQ_Q_EPS:
            raise ValueError(f"Textured face lacks usable absolute UVQ: {face}")
        nu, nv = u / q, v / q
        if not (math.isfinite(nu) and math.isfinite(nv)):
            raise ValueError(f"Textured face lacks usable absolute UVQ: {face}")
        qpos = tuple(_quantize(coord, SU_XYZ_DECIMALS) for coord in pos)
        quv = (_quantize(nu, SU_UV_DECIMALS), _quantize(nv, SU_UV_DECIMALS))
        samples.append((qpos, quv))
    return tuple(sorted(samples))


def bounds(v):
    return isinstance(v, list) and len(v) == 2 and all(vec(t, 3) for t in v) and all(a <= b for a, b in zip(*v))


def keys(rows, key="id"):
    if not isinstance(rows, list):
        raise ValueError("Missing list field")
    out = {}
    for row in rows:
        uid = row.get(key) if isinstance(row, dict) else None
        if not isinstance(uid, str) or not uid.strip() or uid in out:
            raise ValueError("Missing or duplicate identifier: " + str(uid))
        out[uid] = row
    return out


class Files:
    def __init__(self, root):
        self.root = root
        self.checked = {}
        self.documents = {}

    def check(self, ref):
        if not isinstance(ref, dict) or not ref.get("path") or not ref.get("sha256"):
            raise ValueError("Missing evidence path or SHA-256")
        p = resolve(self.root, ref["path"])
        if p not in self.checked:
            self.checked[p] = digest(p)
        if self.checked[p] != ref["sha256"]:
            raise ValueError("File SHA-256 mismatch: " + p.name)
        return p

    def document(self, p):
        if p not in self.documents:
            self.documents[p] = read(p)
        return self.documents[p]


def get_model_hash(doc):
    if not isinstance(doc, dict):
        return None
    for key in ("model_sha256", "source_model_sha256", "scene_sha256"):
        if doc.get(key):
            return doc[key]
    if isinstance(doc.get("model"), dict):
        return doc["model"].get("sha256")
    if str(doc.get("source", "")).lower().endswith((".skp", ".max", ".blend")):
        return doc.get("sha256")
    return None


class Scene:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.root = self.path.parent
        self.data = read(self.path)
        if self.data.get("schema") != "dcc-model-preflight/1" or self.data.get("units") != "mm" or not self.data.get("host"):
            raise ValueError("Unknown scene schema, host, or units")
        self.files = Files(self.root)
        self.model = self.files.check(self.data["model"])
        self.sha = self.data["model"]["sha256"]
        self._su_fingerprints = {}
        self._su_face_bindings = {}
        self._su_materials = None
        self.objects = keys(self.data["objects"])
        if not self.objects:
            raise ValueError("Model contains no verifiable instances")
        self.meshes = self.data.get("meshes", {})
        for key, mesh in self.meshes.items():
            if not isinstance(mesh, dict):
                raise ValueError("Missing geometry sidecar: " + key)
            self.files.check(mesh)
        for uid, ob in self.objects.items():
            if type(ob.get("visible")) is not bool or ob.get("mesh") is not None and str(ob["mesh"]) not in self.meshes:
                raise ValueError("Invalid native instance visibility or geometry reference: " + uid)
            parent = ob.get("parent")
            if parent is not None and parent not in self.objects:
                raise ValueError("Invalid parent instance: " + uid)
        self.census()

    def census(self):
        c=self.data.get("coverage")
        if not isinstance(c,dict):raise ValueError("Missing host independent traversal coverage census")
        actual={}
        for key,m in self.meshes.items():
            p=self.files.check(m);count=0;visible=0
            if m["format"]=="skp-mesh-v1":
                data=p.read_bytes();offset=0
                while offset<len(data):
                    if offset+SU_MESH_FACE.size>len(data):raise ValueError("Truncated geometry sidecar face header")
                    fid,flag,n=SU_MESH_FACE.unpack_from(data,offset)
                    if n<0 or flag not in (0,1):raise ValueError("Invalid face header")
                    offset+=SU_MESH_FACE.size+n*36;count+=1;visible+=flag
                if offset!=len(data):raise ValueError("Truncated geometry triangle stream")
            elif m["format"]=="jsonl-triangles-v1":
                fids=set();shown=set();tris=0
                with p.open(encoding="utf-8-sig") as stream:
                    for line in stream:
                        r=json.loads(line)
                        if len(r.get("xyz",[]))!=3 or not all(vec(v,3) for v in r["xyz"]):raise ValueError("Invalid triangle coordinates")
                        fids.add(r["face"]);tris+=1
                        if r.get("visible",True):shown.add(r["face"])
                count=len(fids);visible=len(shown)
                if m.get("triangles",tris)!=tris:raise ValueError("Actual triangle count mismatch")
            else:raise ValueError("Unknown native sidecar format")
            if count!=m.get("faces",count) or visible!=m.get("visible_faces",visible):raise ValueError("Sidecar face count disagrees with export manifest: "+key)
            actual[key]=(count,visible)
        rendered=[o for o in self.objects.values() if o["visible"]]
        tested={"objects":len(self.objects),"visible_objects":len(rendered),
                "visible_face_occurrences":sum(actual[str(o["mesh"])][1] for o in rendered if o.get("mesh") is not None)}
        for key,val in tested.items():
            if type(c.get("native_"+key)) is not int or c["native_"+key]!=val or c.get("exported_"+key)!=val:
                raise ValueError("Host/export/readback count mismatch: "+key)
        unique={}
        for key,(n,_) in actual.items():
            owner=str(self.meshes[key].get("native_geometry_id",key))
            if owner in unique and unique[owner]!=n:raise ValueError("Shared definition topological face count changed: "+owner)
            unique[owner]=n
        if c.get("native_unique_faces")!=sum(unique.values()) or c.get("unrepresented_ids")!=[]:
            raise ValueError("Native unique face count or unrepresented instances mismatch")
        for desc in self.meshes.values():
            for extension in ("face_materials","face_attributes","face_bindings","uv","uvq","uv_sidecar","faces_sidecar"):
                ref=desc.get(extension)
                if isinstance(ref,dict):
                    self.files.check(ref)
                    if ref.get("materials") and ref.get("materials_sha256"):
                        self.files.check(dict(path=ref["materials"],sha256=ref["materials_sha256"]))

    def su_face_fingerprints(self, ob):
        host = str(self.data["host"]).lower()
        if host != "su" and not host.startswith("sketchup"):
            return {}
        key = str(ob.get("mesh"))
        mesh = self.meshes.get(key)
        if mesh is None or mesh.get("format") != "skp-mesh-v1":
            return {}
        inherited = ob.get("instance_material")
        inherited = str(inherited) if inherited not in (None, 0, "0", "") else None
        cache_key = (key, inherited)
        if cache_key not in self._su_fingerprints:
            try:
                self._su_fingerprints[cache_key] = self._hash_su_faces(mesh, self.su_face_bindings(ob))
            except (OSError, ValueError) as exc:
                raise ValueError(f"SketchUp face material or UV evidence unavailable (definition {key}): {exc}") from exc
        return self._su_fingerprints[cache_key].copy()

    def su_materials(self):
        if self._su_materials is None:
            materials = keys(self.data.get("materials", []))
            if not all(isinstance(row.get("textures"), list) for row in materials.values()):
                raise ValueError("Native material inventory does not declare texture coverage")
            self._su_materials = materials
        return self._su_materials

    def su_face_bindings(self, ob):
        key = str(ob.get("mesh"))
        mesh = self.meshes[key]
        if mesh.get("format") != "skp-mesh-v1":
            raise ValueError("Per-face material bindings require SketchUp native geometry")
        inherited = ob.get("instance_material")
        inherited = str(inherited) if inherited not in (None, 0, "0", "") else None
        cache_key = (key, inherited)
        if cache_key not in self._su_face_bindings:
            self._su_face_bindings[cache_key] = self._read_su_face_bindings(mesh, inherited)
        return self._su_face_bindings[cache_key]

    def _read_su_face_bindings(self, mesh, inherited):
        materials = self.su_materials()
        ref = mesh.get("face_bindings")
        if not isinstance(ref, dict) or ref.get("format") != SU_FACE_BINDINGS:
            raise ValueError("Missing native per-face material sidecar or unknown format")
        binding_data = self.files.check(ref).read_bytes()
        if len(binding_data) % SU_FACE_BINDING.size:
            raise ValueError("Truncated per-face material sidecar")
        bindings = {}
        for face, front, back, visible in SU_FACE_BINDING.iter_unpack(binding_data):
            if face <= 0 or face in bindings or visible not in (0, 1) or min(front, back) < 0:
                raise ValueError(f"Invalid or duplicate per-face material record: {face}")
            raw = tuple(str(mid) if mid else None for mid in (front, back))
            effective = tuple(mid if mid is not None else inherited for mid in raw)
            if any(mid is not None and mid not in materials for mid in (*raw, *effective)):
                raise ValueError(f"Per-face material not registered in native material list: {face}")
            bindings[face] = (visible, raw, effective)
        return bindings

    def _hash_su_faces(self, mesh, bindings):
        materials = self.su_materials()
        uv_rows = self._read_su_uvq(mesh)
        self._check_su_surface_domain(mesh, bindings, uv_rows)
        face_hash = hashlib.sha256()
        uv_hash = hashlib.sha256()
        for face, (visible, raw, effective) in sorted(bindings.items()):
            face_hash.update(json.dumps((face, visible, raw, effective), separators=(",", ":")).encode())
            positions, sides = uv_rows.get(face, ((), ((), ())))
            applied = []
            for material, uvq in zip(effective, sides):
                if not materials.get(material, {}).get("textures"):
                    applied.append(None)
                    continue
                applied.append(_canonical_su_uv(positions, uvq, face))
            uv_hash.update(json.dumps((face, applied), separators=(",", ":")).encode())
        return {"face_bindings": face_hash.hexdigest(), "uv": uv_hash.hexdigest()}

    def _read_su_uvq(self, mesh):
        ref = mesh.get("uvq", mesh.get("uv"))
        if not isinstance(ref, dict) or ref.get("format") != SU_FACE_UVQ:
            return {}
        rows = {}
        with self.files.check(ref).open(encoding="utf-8-sig") as stream:
            for line in stream:
                row = json.loads(line)
                face = row.get("face") if isinstance(row, dict) else None
                if type(face) is not int or face <= 0 or face in rows:
                    raise ValueError(f"Invalid or duplicate UVQ face ID: {face}")
                fields = tuple(row.get(field) for field in ("xyz", "front_uvq", "back_uvq"))
                if any(not isinstance(points, list) or len(points) != 3
                       or not all(vec(point, 3) for point in points) for points in fields):
                    raise ValueError(f"UVQ evidence missing three points or invalid coordinates: {face}")
                xyz, front, back = (
                    tuple(tuple(float(value) if value else 0.0 for value in point) for point in points)
                    for points in fields
                )
                if len(set(xyz)) != 3:
                    raise ValueError(f"Duplicate UVQ sample points: {face}")
                rows[face] = (xyz, (front, back))
        return rows

    def _check_su_surface_domain(self, mesh, bindings, uv_rows):
        faces = set()
        if uv_rows.keys() - bindings.keys():
            raise ValueError("UVQ sidecar contains unregistered faces")
        with self.files.check(mesh).open("rb") as stream:
            while head := stream.read(SU_MESH_FACE.size):
                if len(head) != SU_MESH_FACE.size:
                    raise ValueError("Truncated native geometry face header")
                face, visible, count = SU_MESH_FACE.unpack(head)
                if count < 0 or face in faces or face not in bindings or visible != bindings[face][0]:
                    raise ValueError(f"Face or visibility mismatch between native geometry and per-face material sidecar: {face}")
                faces.add(face)
                if face not in uv_rows:
                    stream.seek(count * 36, os.SEEK_CUR)
                    continue
                triangles = stream.read(count * 36)
                if len(triangles) != count * 36:
                    raise ValueError(f"Truncated native geometry triangle data: {face}")
                vertices = set(struct.iter_unpack("<3f", triangles))
                for point in uv_rows[face][0]:
                    if point not in vertices and not any(
                        all(math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-5) for a, b in zip(point, vertex))
                        for vertex in vertices
                    ):
                        raise ValueError(f"UVQ sample point does not belong to native face: {face}")
        if faces != bindings.keys():
            raise ValueError("Per-face material sidecar face domain disagrees with native geometry")


def measure(rule, m):
    """Return True/False for measured evidence; raise for an incomplete measurement."""
    limits = {"support": ("gap_mm", 2), "clash": ("depth_mm", 3), "finish": ("mismatches", 0),
              "material": ("missing", 0), "coplanar": ("overlap_mm2", 0), "duplicate": ("duplicates", 0),
              "outside": ("outside_mm", 0), "orphans": ("orphans", 0), "scope_change": ("unauthorized", 0)}
    def value(name, signed=False):
        x = m.get(name)
        if not num(x) or (not signed and x < 0):
            raise ValueError("Invalid measured value " + name)
        return x
    if rule in limits:
        key, limit = limits[rule]
        val = value(key)
        if key in ("mismatches", "missing", "duplicates", "orphans", "unauthorized") and not float(val).is_integer():
            raise ValueError("Count cannot be fractional")
        return val <= limit
    if rule == "placement":
        return max(value("gap_mm") - 2, value("penetration_mm") - 3) <= 0
    if rule == "shelf_light":
        x = value("coverage")
        if x > 1:
            raise ValueError("Coverage exceeds 1")
        return x == 1
    if rule == "scale":
        lo, hi = value("min_mm"), value("max_mm")
        if lo > hi:
            raise ValueError("Scale range inverted")
        return lo <= value("length_mm") <= hi
    if rule == "direction":
        angle, limit = value("deviation_deg"), value("limit_deg")
        if max(angle, limit) > 180:
            raise ValueError("Angle exceeds 180")
        return angle <= limit
    raise ValueError("Unknown rule")


class Audit:
    def __init__(self, path, scene):
        self.path = Path(path).resolve()
        self.files = Files(self.path.parent)
        source = self.path.read_bytes()
        self.sha = hashlib.sha256(source).hexdigest()
        self.doc = json.loads(source.decode("utf-8-sig"))
        if self.doc.get("schema") != "dcc-model-audit/1" or self.doc.get("model_sha256") != scene.sha:
            raise ValueError("Specialized evidence does not match current model")
        self.scene = scene
        self.reuse_index = None
        self._reuse_context = None
        if self.doc.get("evidence_index"):
            path = self.files.check(self.doc["evidence_index"])
            self.reuse_index = self.files.document(path)
            if get_model_hash(self.reuse_index) != scene.sha:
                raise ValueError("Evidence index does not belong to current model")

    def _original(self, ref):
        path = self.files.check(ref)
        if path == self.path:
            raise ValueError("Audit checklist cannot reference itself as measurement source")
        return path, self.files.document(path)

    @staticmethod
    def _selected(doc, ref):
        pointer = ref.get("pointer")
        if pointer is None:
            return None
        if not isinstance(pointer, str) or (pointer and not pointer.startswith("/")):
            raise ValueError("Invalid JSON Pointer")
        for token in pointer.split("/")[1:]:
            token = token.replace("~1", "/").replace("~0", "~")
            doc = doc[int(token)] if isinstance(doc, list) else doc[token]
        return doc

    def source(self, ref):
        path, doc = self._original(ref)
        if get_model_hash(doc) != self.scene.sha:
            raise ValueError("Source is not bound to current model: " + path.name)
        return self._selected(doc, ref)

    def _local_reuse(self):
        if self._reuse_context is not None:
            return self._reuse_context
        from workflow import fingerprints, impact, relation_ids

        index = self.reuse_index
        if not isinstance(index, dict) or index.get("schema") != LOCAL_REUSE_SCHEMA:
            raise ValueError("Reused measurement lacks bound local-edit baseline and baseline audit")
        index_root = self.files.check(self.doc["evidence_index"]).parent
        baseline = index["baseline_scene"]
        audit_ref = index["baseline_audit"]
        baseline = dict(baseline, path=str(resolve(index_root, baseline["path"])))
        audit_ref = dict(audit_ref, path=str(resolve(index_root, audit_ref["path"])))
        baseline_path = self.files.check(baseline)
        before = Scene(baseline_path)
        old_path = self.files.check(audit_ref)
        previous = Audit(old_path, before)
        basis = self.doc["approved_basis"]
        previous_basis = previous.doc["approved_basis"]
        self.files.check(basis)
        previous.files.check(previous_basis)
        if basis["sha256"] != previous_basis["sha256"]:
            raise ValueError("Approved basis changed; prior measurements must be re-measured")
        if any(before.data.get(field) != self.scene.data.get(field)
               for field in ("host", "host_version", "units")):
            raise ValueError("Host, host version, or units changed across local edit")

        plan_path = self.files.check(self.doc["change_plan"])
        plan = self.files.document(plan_path)
        actions = keys(plan["actions"])
        old_prints, new_prints = fingerprints(before), fingerprints(self.scene)
        targets = plan["targets"]
        if (plan.get("schema") != "dcc-batch/1" or before.sha == self.scene.sha
                or plan.get("before_sha256") != before.sha
                or plan.get("scene_sha256") != index["baseline_scene"]["sha256"]
                or plan.get("baseline_fingerprints") != old_prints
                or not actions or plan.get("planned") != len(actions)
                or not isinstance(targets, list) or not targets or not set(targets) <= before.objects.keys()):
            raise ValueError("Local-edit baseline disagrees with full native fingerprints in approved change plan")
        changed_ids = {uid for uid in old_prints.keys() | new_prints.keys()
                       if old_prints.get(uid) != new_prints.get(uid)}
        if not changed_ids:
            raise ValueError("Unable to verify local-edit changes from current native scene")
        changed_ids.update(targets)
        changed_ids.update(row["object"] for row in actions.values() if row["action"] != "keep")
        affected = changed_ids | {row["object"] for row in actions.values()}
        rule_path = Path(__file__).resolve().parents[2] / "dcc-modeling-control/references/coupling-rules.json"
        for scene in (before, self.scene):
            seeds = changed_ids & scene.objects.keys()
            if not seeds:
                continue
            result = impact(scene, sorted(seeds))
            self.files.check({"path": str(rule_path), "sha256": result["coupling_rules_sha256"]})
            affected.update(row["object"] for row in result["objects"])
            # Close only recorded relations. Spatial proximity remains a one-hop candidate.
            links = {uid: set() for uid in scene.objects}
            for uid, row in scene.objects.items():
                neighbors = set().union(*(relation_ids(row, key) for key in ("host", "rest_on", "companions")))
                for other in neighbors & scene.objects.keys():
                    links[uid].add(other)
                    links[other].add(uid)
            pending = list(seeds)
            related = set(seeds)
            while pending:
                uid = pending.pop()
                more = links[uid] - related
                related.update(more)
                pending.extend(more)
            affected.update(related)
        for path, sha in before.files.checked.items():
            self.files.check({"path": str(path), "sha256": sha})
        self.files.check({"path": str(old_path), "sha256": previous.sha})
        provenance = {"baseline_model_sha256": before.sha, "baseline_scene": baseline,
                      "baseline_audit": audit_ref, "approved_basis_sha256": basis["sha256"]}
        self._reuse_context = previous, (old_prints.keys() & new_prints.keys()) - affected, provenance
        return self._reuse_context

    def _measurement_source(self, rule, key, row):
        ref = row["source"]
        path, doc = self._original(ref)
        value = self._selected(doc, ref)
        if get_model_hash(doc) == self.scene.sha:
            return value, None
        if (rule not in LOCAL_REUSE_RULES or "probe" in row or ref.get("fields") or not ref.get("pointer")
                or not isinstance(value, dict) or not isinstance(value.get("objects"), list)
                or set(value["objects"]) != set(row["objects"]) or not isinstance(value.get("metric"), dict)
                or value["metric"] != row.get("metric")):
            raise ValueError("Reused measurement must point directly to reusable object source and metric")
        previous, reusable, provenance = self._local_reuse()
        if get_model_hash(doc) != previous.scene.sha or not set(row["objects"]) <= reusable:
            raise ValueError("Reused measurement object, coupled neighbor, or revision is affected by current changes")
        old_rule = previous.doc.get("rules", {}).get(rule)
        if not isinstance(old_rule, dict):
            raise ValueError("Reused measurement lacks baseline audit for same rule")
        old_scope = previous.source(old_rule["scope_source"])
        old_row = keys(old_rule["rows"]).get(key)
        if old_row is None:
            raise ValueError("Reused measurement lacks baseline audit row with same ID")
        original = old_row["source"]
        original_path = previous.files.check(original)
        if (not isinstance(old_scope, list) or set(old_scope) != set(old_rule["scope"])
                or not set(row["objects"]) <= set(old_scope)
                or not isinstance(old_row.get("objects"), list) or set(old_row["objects"]) != set(row["objects"])
                or old_row.get("position_mm") != row["position_mm"] or old_row.get("metric") != row["metric"]
                or "probe" in old_row or original.get("fields") or original_path != path
                or original["sha256"] != ref["sha256"] or original.get("pointer") != ref["pointer"]
                or previous.source(original) != value):
            raise ValueError("Reused measurement does not reconcile item-by-item with baseline audit object, source, and metric")
        for checked_path, sha in previous.files.checked.items():
            self.files.check({"path": str(checked_path), "sha256": sha})
        return value, provenance

    def evaluate(self, rule):
        r = self.doc.get("rules", {}).get(rule)
        if not isinstance(r, dict) or not str(r.get("applicability", "")).strip():
            raise ValueError("Missing applicability scope and screening basis")
        selection=self.source(r["scope_source"])
        scope = r["scope"]
        if not isinstance(scope, list) or len(scope) != len(set(scope)) or not set(scope).issubset(self.scene.objects):
            raise ValueError("Invalid instance coverage scope")
        if scope and not isinstance(selection,list):
            raise ValueError("Applicable objects cannot trace back to independent screening list")
        if isinstance(selection,list) and set(selection)!=set(scope):
            raise ValueError("Scope differs from object set in screening source")
        if not scope and not str(r.get("empty_reason", "")).strip():
            raise ValueError("Empty scope lacks screening result executed on current model")
        if not scope and not (isinstance(selection,dict) and selection.get("count")==0 and selection.get("tested_count",0)>=len(self.scene.objects)):
            raise ValueError("Zero applicability scope lacks full-instance screening record")
        rows = keys(r.get("rows"))
        seen = set()
        details = []
        for key, row in rows.items():
            objs = row.get("objects")
            if not isinstance(objs, list) or not objs or not set(objs).issubset(scope):
                raise ValueError("Cannot locate checked objects: " + key)
            if not vec(row.get("position_mm"), 3) or not str(row.get("method", "")).strip():
                raise ValueError("Missing measurement method or position: " + key)
            actual, reuse = self._measurement_source(rule, key, row)
            if isinstance(actual,dict) and isinstance(actual.get("objects"),list) and set(actual["objects"])!=set(objs):
                raise ValueError("Objects differ from evidence source: "+key)
            if row.get("source", {}).get("pointer") is not None and isinstance(actual, dict) and "metric" in actual and actual["metric"] != row.get("metric"):
                raise ValueError("Source metric differs from submitted row: " + key)
            metric=row.get("metric")
            if "probe" in row:
                from geometry_checks import measure_probe
                metric=measure_probe(rule,row["probe"],objs,self.scene)
            else:
                fields=row["source"].get("fields")
                if fields:
                    original={key:self.source(dict(row["source"],pointer=ptr)) for key,ptr in fields.items()}
                else:
                    original=actual.get("metric",actual) if isinstance(actual,dict) else None
                if not isinstance(original,dict) or not isinstance(metric,dict) or any(k not in original or original[k]!=v for k,v in metric.items()):
                    raise ValueError("Metric fields cannot be reconciled against measurement source: "+key)
            if not isinstance(metric,dict):
                raise ValueError("Missing recomputable measurement")
            verdict = measure(rule, metric)
            seen.update(objs)
            result = {"id":key,"objects":objs,"position_mm":row["position_mm"],"method":row["method"],
                      "metric":metric,"source":row["source"],"status":PASS if verdict else FAIL,
                      "priority":priority(rule, dict(row,metric=metric), self.scene)}
            if reuse:
                result["reused_evidence"] = reuse
            details.append(result)
        if seen != set(scope):
            raise ValueError("Uncovered applicable objects: " + ", ".join(sorted(set(scope)-seen)[:10]))
        return details, len(scope)


def priority(rule, row, scene):
    if row.get("priority") != "P2" or rule not in ("coplanar", "clash", "direction"):
        return "P0"
    if not row.get("minor_reason") or any(scene.objects[x].get("role") not in ("decor", "plant") for x in row["objects"]):
        return "P0"
    metric = row["metric"]
    small = rule=="coplanar" and metric.get("overlap_mm2", math.inf)<=1 or rule=="clash" and metric.get("depth_mm", math.inf)<=3.5 or rule=="direction" and metric.get("deviation_deg", math.inf)<=5
    return "P2" if small else "P0"
