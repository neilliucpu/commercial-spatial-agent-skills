"""Geometry and native relationship measurements. Positions use millimetres throughout."""
import hashlib
import json
import math
import struct
from itertools import combinations
from pathlib import Path
from evidence import FAIL, PASS, UNKNOWN, bounds, get_model_hash, keys, num, vec

def xyz(world, p):
    if not vec(world,16) or not vec(p,3):
        raise ValueError("Missing valid world transform or triangle coordinates")
    return tuple(sum(world[4*i+j]*p[j] for j in range(3))+world[4*i+3] for i in range(3))

def mesh_triangles(scene, ob):
    m=scene.meshes[str(ob["mesh"])]
    p=scene.files.check(m)
    if m["format"]=="jsonl-triangles-v1":
        with p.open(encoding="utf-8-sig") as stream:
            for line in stream:
                tri=json.loads(line)
                if tri.get("visible") is False: continue
                yield tri["face"],tuple(xyz(ob["world"],v) for v in tri["xyz"])
    elif m["format"]=="skp-mesh-v1":
        with p.open("rb") as stream:
            while True:
                head=stream.read(16)
                if not head: break
                if len(head)!=16: raise ValueError("Truncated native face header")
                fid,visible,n=struct.unpack("<qii",head)
                if n<0: raise ValueError("Invalid triangle count")
                for _ in range(n):
                    raw=stream.read(36)
                    if len(raw)!=36:raise ValueError("Truncated native triangle")
                    if visible:
                        coords=struct.unpack("<9f",raw)
                        yield fid,tuple(xyz(ob["world"],list(coords[i:i+3])) for i in (0,3,6))
    else:
        raise ValueError("Unsupported triangle sidecar format: "+str(m["format"]))

def sub(a,b):return tuple(x-y for x,y in zip(a,b))
def dot(a,b):return sum(x*y for x,y in zip(a,b))
def cross(u,v):return (u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0])
def det(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])

def intersection_area(a,b):
    """Coplanar 3D triangle intersection, with edge/point contacts measuring zero."""
    n=cross(sub(a[1],a[0]),sub(a[2],a[0]))
    norm=math.sqrt(dot(n,n))
    if norm<1e-10 or any(abs(dot(n,sub(v,a[0])))/norm>1e-5 for v in b):
        return 0.
    axis=max(range(3),key=lambda k:abs(n[k]))
    keep=[k for k in range(3) if k!=axis]
    project=lambda v:(v[keep[0]],v[keep[1]])
    poly=list(map(project,a)); clip=list(map(project,b))
    orientation=1 if det(*clip)>0 else -1
    for i,c in enumerate(clip):
        d=clip[(i+1)%3]
        out=[]
        for j,x in enumerate(poly):
            y=poly[(j+1)%len(poly)]
            sx,sy=orientation*det(c,d,x),orientation*det(c,d,y)
            if sx>=0:out.append(x)
            if (sx>0 and sy<0) or (sx<0 and sy>0):
                t=sx/(sx-sy);out.append(tuple(e+t*(f-e) for e,f in zip(x,y)))
        poly=out
    if len(poly)<3:return 0.
    origin=poly[0]
    return abs(sum(det(origin,poly[i],poly[i+1]) for i in range(1,len(poly)-1)))*norm/(2*abs(n[axis]))

def bb(ob):
    b=ob.get("bounds_mm")
    if not bounds(b):raise ValueError("Missing native bounding box: "+ob["id"])
    return b

def subset_mesh(scene, ob, faces=None, cap=2000):
    target=set(map(str,faces)) if faces is not None else None
    tris=[]
    for fid,v in mesh_triangles(scene,ob):
        if target is None or str(fid) in target:
            tris.append((str(fid),v))
            if len(tris)>cap:raise ValueError("Complex mesh requires full spatial index or native narrow-phase intersection evidence")
    if not tris or target is not None and target!={i for i,_ in tris}:raise ValueError("Incomplete local triangles")
    return tris

def check_box(scene,ob):
    if not hasattr(scene,"box_cache"): scene.box_cache={}
    if ob["id"] in scene.box_cache:return
    b=bb(ob);span=sub(b[1],b[0]);groups={}
    if min(span)<=0:raise ValueError("Non-volumetric geometry")
    for _,tri in subset_mesh(scene,ob):
        planes=[(k,s) for k in range(3) for s in (0,1) if all(abs(v[k]-b[s][k])<1e-4 for v in tri)]
        if len(planes)!=1 or any(v[k]<b[0][k]-1e-4 or v[k]>b[1][k]+1e-4 for v in tri for k in range(3)):
            raise ValueError("Geometry is not a solid axis-aligned box; narrow-phase intersection evidence required")
        groups.setdefault(planes[0],[]).append(tri)
    for k in range(3):
        for side in (0,1):
            tris=groups.get((k,side),[])
            expected=math.prod(span[i] for i in range(3) if i!=k)
            areas=sum(abs(cross(sub(t[1],t[0]),sub(t[2],t[0]))[k])/2 for t in tris)
            if abs(areas-expected)>max(1e-5,expected*1e-6) or any(intersection_area(a,c)>1e-6 for a,c in combinations(tris,2)):
                raise ValueError("Bounding box faces incomplete or have overlapping triangles")
    scene.box_cache[ob["id"]]=True

def geometrical_signature(scene,ob):
    # Quantization only selects near-coincident candidates. Canonicalized triangles include world position.
    return tuple(sorted(tuple(sorted(tuple(round(x,4) for x in p) for p in tr)) for _,tr in subset_mesh(scene,ob)))

def _shelf_coverage(scene, probe, objects):
    levels = probe["levels"]
    if (not isinstance(levels, list) or not levels or len(set(levels)) != len(levels)
            or not set(levels) <= set(objects)):
        raise ValueError("Per-shelf strip lighting coverage must reference unique inspected shelves")
    axis = {"x": 0, "y": 1}[probe["span_axis"]]
    minimum, downward = probe["min_span_fraction"], probe["min_downward_cos"]
    low, high = probe["min_height_mm"], probe["max_height_mm"]
    if (not all(num(value) for value in (minimum, downward, low, high))
            or not 0 < minimum <= 1 or not 0 <= downward <= 1 or low > high):
        raise ValueError("Invalid shelf light design coverage thresholds")
    emitters = keys(scene.data["lights"])
    expected = probe.get("emitters_by_level")
    if expected is not None:
        if not isinstance(expected, dict) or set(expected) != set(levels):
            raise ValueError("Strip light service mapping does not cover all inspected shelves")
        if any(not isinstance(ids, list) or len(ids) != len(set(ids)) or not set(ids) <= emitters.keys()
               for ids in expected.values()):
            raise ValueError("Registered strip light missing or duplicated in current host export")
    covered = 0
    for shelf in levels:
        box = bb(scene.objects[shelf])
        span = box[1][axis] - box[0][axis]
        if span <= 0:
            raise ValueError("Invalid actual shelf span")
        light_ids = {uid for uid, row in emitters.items() if row.get("host") == shelf}
        if expected is not None:
            light_ids.update(expected[shelf])
        intervals = []
        for uid in sorted(light_ids):
            light = emitters[uid]
            host, enabled, emissive = (light.get(key) for key in ("host", "enabled", "emissive"))
            if host not in scene.objects:
                raise ValueError("Strip light receiving host lacks evidence: " + uid)
            if host != shelf:
                continue
            if enabled is False or emissive is False:
                continue
            if enabled is not True or emissive is not True:
                raise ValueError("Strip light enabled or emissive state lacks host measurement: " + uid)
            source = light.get("source")
            if light.get("type") == "VRayScene" and source is None:
                raise ValueError("Proxy strip light lacks same-revision verifiable light file: " + uid)
            if source is not None:
                scene.files.check(source)
            ends, direction = light.get("world_endpoints_mm"), light.get("direction_world")
            if (not isinstance(ends, list) or len(ends) != 2 or not all(vec(p, 3) for p in ends)
                    or ends[0] == ends[1] or not vec(direction, 3) or not dot(direction, direction)):
                raise ValueError("Strip light position, length, or emission direction lacks host measurement: " + uid)
            if -direction[2] / math.sqrt(dot(direction, direction)) < downward:
                continue
            if not all(low <= p[2] - box[1][2] <= high
                       and box[0][1-axis] <= p[1-axis] <= box[1][1-axis] for p in ends):
                continue
            left, right = sorted((ends[0][axis], ends[1][axis]))
            intervals.append((max(left, box[0][axis]), min(right, box[1][axis])))
        end = box[0][axis]
        lit = 0.0
        for left, right in sorted(intervals):
            lit += max(0, right - max(end, left))
            end = max(end, right)
        covered += lit / span >= minimum
    return {"coverage": covered / len(levels)}


APERTURE_RULE = "apertures"
APERTURE_NAME = "Finished Aperture Clear Opening, Frame Anchorage & Swing Sweep"


def _aperture_witness(scene, entry, allowed, cache):
    from seam_checks import on_triangle

    uid, face, point = entry["object"], entry["face"], entry["point_mm"]
    if (uid not in allowed or not scene.objects[uid]["visible"] or scene.objects[uid].get("mesh") is None
            or type(face) is not int or face < 0 or not vec(point, 3)):
        raise ValueError("Aperture measurement point does not locate an inspected visible solid")
    if uid not in cache:
        faces = {}
        for fid, tri in mesh_triangles(scene, scene.objects[uid]):
            faces.setdefault(fid, []).append(tri)
        cache[uid] = faces
    if not any(on_triangle(point, tri) for tri in cache[uid].get(face, ())):
        raise ValueError("Aperture measurement point does not lie on native face")
    return point


def _aperture_pair(scene, pair, allowed, cache, axis=None):
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError("Aperture measurement must provide two native witness points")
    a, b = (_aperture_witness(scene, item, allowed, cache) for item in pair)
    delta = sub(a, b)
    length = math.sqrt(dot(delta, delta))
    if ((axis == "height" and math.hypot(*delta[:2]) > 0.005)
            or (axis == "width" and abs(delta[2]) > 0.005)
            or (axis is not None and length <= 0.005)):
        raise ValueError("Aperture clear-opening witness point direction or length is invalid")
    return length


def _opening_metrics(scene, row, proof, cache):
    uid = row["id"]
    if scene.objects[uid].get("role") not in ("door", "window"):
        raise ValueError("Approved aperture scope does not point to a registered door or window")
    parts = {field: row.get(field) for field in ("opening", "frame", "support", "leaf")}
    opening, frame, support, leaf = (parts[key] for key in ("opening", "frame", "support", "leaf"))
    if (not isinstance(proof, dict) or proof.get("id") != uid
            or any(proof.get(key) != value for key, value in parts.items())
            or not all(part in scene.objects for part in (opening, frame, support))
            or frame == support):
        raise ValueError("Aperture proof does not reconcile with approved opening, frame/track, and support identities")

    approved = row["sweep"]
    sweep = proof["sweep"]
    mode = approved["mode"]
    if mode not in ("none", "hinge", "slide") or sweep.get("mode") != mode:
        raise ValueError("Aperture swing/slide mode lacks same-revision proof")
    min_width, min_height = row["min_width_mm"], row["min_height_mm"]
    max_anchor = row["max_anchor_gap_mm"]
    if (not all(num(value) for value in (min_width, min_height, max_anchor))
            or min_width <= 0 or min_height <= 0 or max_anchor < 0):
        raise ValueError("Invalid approved aperture clear-opening or anchorage limits")
    pair_objects = {opening, frame, support}
    width = _aperture_pair(scene, proof["width"], pair_objects, cache, "width")
    height = _aperture_pair(scene, proof["height"], pair_objects, cache, "height")
    anchors = proof["anchors"]
    if (not isinstance(anchors, list) or not anchors
            or any(not isinstance(pair, list) or {item["object"] for item in pair} != {frame, support}
                   for pair in anchors)):
        raise ValueError("Frame/track and support solid lack verifiable native anchor points")
    anchor = max(_aperture_pair(scene, pair, {frame, support}, cache) for pair in anchors)
    metric = {"width_mm": width, "height_mm": height, "anchor_gap_mm": anchor,
              "min_width_mm": min_width, "min_height_mm": min_height, "max_anchor_gap_mm": max_anchor}
    failed = []
    if width < min_width - 1e-6 or height < min_height - 1e-6:
        failed.append("finished clear opening below minimum")
    if anchor > max_anchor + 1e-6:
        failed.append("frame-to-support anchor gap exceeds limit")
    if mode != "none":
        interval = approved["interval"]
        actual, minimum = sweep["min_clearance_mm"], approved["min_clearance_mm"]
        obstacles = sweep["obstacles"]
        if (leaf not in scene.objects or not scene.objects[leaf]["visible"] or scene.objects[leaf].get("mesh") is None
                or not vec(interval, 2) or interval[0] >= interval[1] or sweep.get("interval") != interval
                or sweep.get("complete") is not True or not isinstance(sweep.get("method"), str)
                or not sweep["method"].strip() or not num(actual) or not num(minimum)
                or not isinstance(obstacles, list) or not obstacles or len(obstacles) != len(set(obstacles))
                or leaf in obstacles or any(obstacle not in scene.objects
                                            or not scene.objects[obstacle]["visible"]
                                            or scene.objects[obstacle].get("mesh") is None
                                            for obstacle in obstacles)):
            raise ValueError("Leaf full-travel sweep, obstacles, or actual clearance unverified")
        metric.update(sweep_clearance_mm=actual, min_sweep_clearance_mm=minimum)
        if actual < minimum - 1e-6:
            failed.append("full-travel swing/slide clearance below minimum")
    elif leaf is not None:
        raise ValueError("Operable leaf lacks approved sweep range")
    return metric, failed


def _aperture_source(audit, reference):
    path = audit.files.check(reference)
    if get_model_hash(audit.files.document(path)) != audit.scene.sha:
        raise ValueError("Aperture native specialized evidence does not belong to current saved model")
    return audit.source(reference)


def evaluate_apertures(scene, audit):
    if audit is None or APERTURE_RULE not in audit.doc:
        return None
    rows, cache = [], {}
    scope_count = 0
    try:
        design = audit.doc[APERTURE_RULE]
        scope, expected = design["scope"], keys(design["rows"])
        selection = _aperture_source(audit, design["scope_source"])
        if (design.get("required") is not True or not isinstance(scope, list) or not scope
                or len(scope) != len(set(scope)) or set(scope) != expected.keys()
                or not isinstance(selection, list) or len(selection) != len(set(selection))
                or set(scope) != set(selection) or not set(scope) <= scene.objects.keys()):
            raise ValueError("Mandatory aperture scope does not reconcile with same-revision screening registry")
        scope_count = len(scope)
        for uid in scope:
            row = expected[uid]
            result = {"id": uid, "inspection_key": "native_aperture", "objects": [uid],
                      "position_mm": row.get("position_mm"), "source": row.get("source"), "priority": "P0"}
            try:
                if not vec(row.get("position_mm"), 3):
                    raise ValueError("Missing aperture inspection position")
                proof = _aperture_source(audit, row["source"])
                metric, failed = _opening_metrics(scene, row, proof, cache)
                result.update(metric=metric, status=FAIL if failed else PASS,
                              reason="; ".join(failed) if failed else "Within approved aperture limits")
            except (ValueError, TypeError, KeyError, OSError, IndexError, OverflowError, AttributeError) as exc:
                result.update(status=UNKNOWN, reason=str(exc))
            rows.append(result)
    except (ValueError, TypeError, KeyError, OSError, IndexError, OverflowError, AttributeError) as exc:
        rows.append({"id": "coverage", "objects": [], "status": UNKNOWN, "priority": "P0", "reason": str(exc)})
    failures = [row for row in rows if row["status"] == FAIL]
    unknown = [row for row in rows if row["status"] == UNKNOWN]
    status = FAIL if failures else UNKNOWN if unknown else PASS
    return {"name": APERTURE_NAME, "scope_count": scope_count, "status": status, "rows": rows,
            "verified_rows": len(rows) - len(failures) - len(unknown), "failures": failures,
            "coverage_error": unknown[0]["reason"] if unknown else None}, failures + unknown


def measure_probe(rule,probe,objs,scene):
    """Compute from the dump. Exact complex-host receipts can supply unsupported geometry."""
    obj=scene.objects;os=[obj[x] for x in objs]
    if not os:raise ValueError("Missing objects")
    kind=probe.get("kind")
    if rule in ("support","placement") and kind=="box_support":
        child,host=obj[probe["child"]],obj[probe["host"]]
        if {child["id"],host["id"]}!=set(objs):raise ValueError("Support reference disagrees with inspected objects")
        check_box(scene,child);check_box(scene,host)
        a,b=bb(child),bb(host)
        if min(min(a[1][k],b[1][k])-max(a[0][k],b[0][k]) for k in (0,1))<=0:
            raise ValueError("No XY bearing overlap; reassign support surface")
        z=a[0][2]-b[1][2]
        return {"gap_mm":max(0,z),"penetration_mm":max(0,-z)}
    if rule=="clash" and kind=="box_pair":
        if len(os)!=2:raise ValueError("Clash check requires two objects")
        for o in os:check_box(scene,o)
        a,b=map(bb,os)
        return {"depth_mm":max(0,min(min(a[1][k]-b[0][k],b[1][k]-a[0][k]) for k in range(3)))}
    if rule=="coplanar" and kind=="face_overlap":
        one=obj[probe["a"]];two=obj[probe["b"]]
        if {one["id"],two["id"]}!=set(objs):raise ValueError("Face inspection scope mismatch")
        aa=subset_mesh(scene,one,probe.get("faces_a"));bb_=subset_mesh(scene,two,probe.get("faces_b"))
        if len(aa)*len(bb_)>1000000:raise ValueError("Accelerated full native narrow-phase intersection required")
        value=max((intersection_area(a,b) for fa,a in aa for fb,b in bb_ if one!=two or fa!=fb),default=0.)
        return {"overlap_mm2":0. if value<1e-7 else value}
    if rule=="duplicate" and kind=="mesh_identity":
        sigs=[geometrical_signature(scene,o) for o in os]
        return {"duplicates":len(sigs)-len(set(sigs))}
    if rule in ("finish","material") and kind=="material_bindings":
        mats={m["id"]:m for m in scene.data["materials"]}
        bindings=[o.get("materials") for o in os]
        if any(not isinstance(v,list) for v in bindings):raise ValueError("Effective visible face materials not read back")
        if rule=="finish":
            expected=probe["expected_material"]
            if expected not in mats:raise ValueError("Specified finish not in material library")
            return {"mismatches":sum(not v or any(m!=expected for m in v) for v in bindings)}
        missing=0
        for instance in bindings:
            if not instance:missing+=1
            for mid in instance:
                m=mats.get(mid)
                if m is None or m.get("placeholder") is True:missing+=1;continue
                if m.get("placeholder") is None:raise ValueError("Placeholder material classification not provided")
                if m.get("textures") is None:raise ValueError("Texture slots not checked")
                for tex in m["textures"]:
                    try:scene.files.check(tex)
                    except (OSError,ValueError):missing+=1
        return {"missing":missing}
    if rule=="scale" and kind=="extent":
        if len(os)!=1:raise ValueError("Scale check requires one object or aisle")
        k={"x":0,"y":1,"z":2}[probe["axis"]];a=bb(os[0])
        return {"length_mm":a[1][k]-a[0][k],"min_mm":probe["min_mm"],"max_mm":probe["max_mm"]}
    if rule=="direction" and kind=="vector":
        axis=probe["axis"];angle=probe["expected"];o=os[0]
        if axis in ("x","y","z"):
            mat=o["world"];i="xyz".index(axis);v=[mat[4*r+i] for r in range(3)]
        else:
            v=o.get(axis) # e.g. a native UV grain axis, explicitly transformed to world coordinates
        if not vec(v,3) or not vec(angle,3) or dot(v,v)*dot(angle,angle)==0:raise ValueError("Missing orientation evidence")
        c=dot(v,angle)/math.sqrt(dot(v,v)*dot(angle,angle))
        if probe.get("bidirectional"):c=abs(c)
        return {"deviation_deg":math.degrees(math.acos(max(-1,min(1,c)))),"limit_deg":probe["limit_deg"]}
    if rule=="outside" and kind=="rectangular_envelope":
        env=probe["bounds_mm"]
        if not bounds(env) or not probe.get("confirmed_rectangular"):raise ValueError("Requires drawing-confirmed rectangular boundary or true polygon measurement")
        return {"outside_mm":max([0.]+[v for ob in os for a in [bb(ob)] for k in range(3) for v in [env[0][k]-a[0][k],a[1][k]-env[1][k]]])}
    if rule == "orphans" and kind == "shared_services":
        expected = probe["providers"]
        if not isinstance(expected, dict) or set(expected) != set(objs):
            raise ValueError("Shared service provider scope disagrees with inspected instances")
        count = 0
        for provider, consumers in expected.items():
            if (obj[provider].get("role") not in ("cable_tray", "hanger")
                    or not isinstance(consumers, list) or len(consumers) != len(set(consumers))
                    or provider in consumers or not set(consumers) <= obj.keys()):
                raise ValueError("Shared cable tray or hanger service list fails to reconcile with native instances")
            actual = {uid for uid, row in obj.items() if row["visible"] and uid != provider
                      and provider in (row.get("host"), row.get("rest_on"))}
            count += not obj[provider]["visible"] or not actual or actual != set(consumers)
        return {"orphans": count}
    if rule=="orphans" and kind=="required_hosts":
        count=0
        for o in os:
            h=o.get("host")
            count+=not h or h not in obj or not obj[h]["visible"] or obj[h].get("role") not in probe["allowed_host_roles"]
        return {"orphans":count}
    if rule == "shelf_light" and kind == "shelf_receivers":
        return _shelf_coverage(scene, probe, objs)
    if rule=="scope_change" and kind=="baseline_diff":
        from workflow import changed
        base=probe["baseline"]
        from evidence import Scene
        before=Scene(scene.files.check(base));actual=changed(before,scene)
        return {"unauthorized":len(actual-set(probe["allowed"]))}
    raise ValueError("No supported measurement probe or specialized evidence for current host: "+str(kind))
