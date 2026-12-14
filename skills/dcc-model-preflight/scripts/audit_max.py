"""3ds Max / pymxs in-host export. Set DCC_PREFLIGHT_OUT and load a saved .max."""
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import sys
from collections import defaultdict
import pymxs
from pymxs import runtime as rt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from export_io import Writer, atomic_json, digest
from geometry_checks import cross, dot, sub, xyz as project_point
from seam_checks import IDENTITY, ROLES, frame_transform, stable_key, witness_point

def xyz(p):
    return [p.x,p.y,p.z]

def prop(obj,n):
    try:return getattr(obj,n)
    except (RuntimeError,AttributeError):return None

def key(obj):return str(rt.getHandleByAnim(obj)) if obj is not None else None
def submat(mat,face_id):
    if mat is None:return None
    ids=prop(mat,'materialIDList');mats=prop(mat,'materialList')
    if ids is not None and mats is not None:
        for i,m in zip(ids,mats):
            if int(i)==face_id:return m
        return None
    return mat


def effective_submat(root, face_id, material):
    """Confirm the evaluated face selected exactly one enabled Multi/Sub slot."""
    ids = prop(root, "materialIDList")
    if ids is None:
        return material
    enabled = prop(root, "mapEnabled")
    if enabled is None or len(ids) != len(enabled):
        return None
    matches = [active for slot, active in zip(ids, enabled) if int(slot) == face_id]
    return material if len(matches) == 1 and matches[0] is True else None


def texture_file(filename):
    path = Path(str(filename))
    if not path.is_file():
        try:
            path = Path(str(rt.mapPaths.getFullFilePath(str(filename))))
        except RuntimeError:
            return None
    return path.resolve() if path.is_file() else None


def describe(mat):
    c=prop(mat,"base_color") or prop(mat,"diffuse")
    col=[round(float(getattr(c,k))) for k in ("r","g","b")] if hasattr(c,"r") else None
    maps=[];seen=set()
    def visit(node):
        if not node or key(node) in seen:return
        seen.add(key(node))
        fn=prop(node,"filename") or prop(node,"HDRIMapName")
        if fn:
            f=texture_file(fn)
            maps.append(dict(path=str(f) if f else str(fn),embedded=False,sha256=digest(f) if f else None))
        for i in range(1,int(rt.getNumSubTexmaps(node))+1):
            ch=rt.getSubTexmap(node,i)
            if ch:visit(ch)
    visit(mat)
    return dict(id=key(mat),name=str(mat.name),color=col,textures=maps)

def attrs(node):
    result={}
    for field in ("role","assembly_id","host","rest_on","companions","serves","mount","tier","evidence"):
        value=rt.getUserProp(node,field)
        if value is None:continue
        value=str(value)
        if value.startswith("["):
            try:value=json.loads(value)
            except ValueError:pass
        result[field]=value
    return result


def native_metadata(node, field):
    value = rt.getUserPropVal(node, field, asString=True)
    return str(value).strip() if value is not None else ""


def native_context():
    return {"frame_ticks": int(rt.execute("sliderTime as integer")),
            "renderer_class": str(rt.classOf(rt.renderers.current))}


def normalized(vector):
    length = math.sqrt(dot(vector, vector))
    if not math.isfinite(length) or length == 0:
        raise ValueError("Degenerate native vector")
    return [axis / length for axis in vector]


def native_light(node, row, factor, render_visible):
    ident = row["id"]
    cls = str(rt.classOf(node))
    multiplier = prop(node, "multiplier")
    power = prop(node, "units")
    unit = "multiplier" if cls.lower() in {"omnilight", "free_spot", "target_spot", "free_directional", "target_directional"} else None
    enabled = prop(node, "on") if cls.lower() == "vraylight" else prop(node, "enabled")
    light = dict(id=ident, type=cls, enabled=(bool(enabled) and render_visible)
                 if type(render_visible) is bool and type(enabled) is bool else None,
                 intensity=float(multiplier) if type(multiplier) in (int, float) else None,
                 unit=unit, native_unit_setting=str(power) if power is not None else None,
                 world=row["world"], host=row.get("host"), serves=row.get("serves"), emissive=None,
                 world_endpoints_mm=None, direction_world=None)
    if (cls.lower() != "vraylight" or prop(node, "type") != 0
            or prop(node, "DoubleSided") is not False or prop(node, "skylightPortal") is not False):
        return light
    affect_diffuse = prop(node, "affect_diffuse")
    contribution = prop(node, "diffuse_contribution")
    color = prop(node, "color")
    texture = prop(node, "texmap") if prop(node, "texmap_on") else None
    exclusions = prop(node, "excludeList")
    if (light["intensity"] is not None and type(affect_diffuse) is bool and type(contribution) in (int, float)
            and prop(node, "color_mode") == 0 and color is not None and texture is None
            and prop(node, "includeList") is None and exclusions is not None and len(exclusions) == 0):
        light["emissive"] = (light["intensity"] > 0 and affect_diffuse and contribution > 0
                             and max(color.r, color.g, color.b) > 0)
    half_sizes = [prop(node, "size0"), prop(node, "size1")]
    if any(type(value) not in (int, float) or value <= 0 for value in half_sizes):
        return light
    transform = node.objectTransform
    x, y, z = [xyz(transform.row1), xyz(transform.row2), xyz(transform.row3)]
    normal = cross(x, y)
    if dot(normal, z) <= 1e-12:
        return light
    # A plane emitter's local XY aperture and -Z emitting side are evaluated in world space.
    axis = max(range(2), key=lambda i: dot((x, y)[i], (x, y)[i]) * half_sizes[i] ** 2)
    ends = []
    for sign in (-1, 1):
        local = [0, 0, 0]
        local[axis] = sign * half_sizes[axis]
        ends.append([value * factor for value in xyz(rt.Point3(*local) * transform)])
    light.update(world_endpoints_mm=ends, direction_world=normalized([-value for value in normal]))
    return light


def effective_bitmap(mat):
    """Support a direct enabled bitmap with explicit unmodified texture coordinates."""
    if mat is None:
        return None
    cls = str(rt.classOf(mat)).casefold()
    slots = {"standard": ("diffuseMap", "diffuseMapEnable", "diffuseMapAmount"),
             "standardmaterial": ("diffuseMap", "diffuseMapEnable", "diffuseMapAmount"),
             "vraymtl": ("texmap_diffuse", "texmap_diffuse_on", "texmap_diffuse_multiplier")}
    if cls not in slots:
        return None
    diffuse, enabled, amount = slots[cls]
    if prop(mat, enabled) is not True or prop(mat, amount) != 100:
        return None
    bitmap = prop(mat, diffuse)
    if bitmap is None or str(rt.classOf(bitmap)).casefold() != "bitmaptexture":
        return None
    coords = prop(bitmap, "coordinates")
    if coords is None or prop(coords, "mappingType") != 0 or prop(coords, "mapping") != 0:
        return None
    identity = {"U_Tiling": 1, "V_Tiling": 1, "U_Offset": 0, "V_Offset": 0,
                "U_Angle": 0, "V_Angle": 0, "W_Angle": 0, "U_Mirror": False,
                "V_Mirror": False, "U_Tile": True, "V_Tile": True, "UVW_Type": 0, "Noise_On": False,
                "realWorldScale": False}
    if any(prop(coords, name) != expected for name, expected in identity.items()):
        return None
    if prop(bitmap, "apply") is not False or prop(bitmap, "useJitter") is not False:
        return None
    channel = prop(coords, "mapChannel")
    path = texture_file(prop(bitmap, "filename") or "")
    if type(channel) is not int or channel <= 0 or path is None:
        return None
    return channel, digest(path)


def triangle_map(mesh, face, binding):
    if binding is None:
        return None
    channel, texture = binding
    if (channel >= int(rt.meshop.getNumMaps(mesh)) or not rt.meshop.getMapSupport(mesh, channel)
            or int(rt.meshop.getNumMapFaces(mesh, channel)) != int(mesh.numfaces)):
        return None
    ids = [int(value) for value in xyz(rt.meshop.getMapFace(mesh, channel, face))]
    size = int(rt.meshop.getNumMapVerts(mesh, channel))
    if not all(0 < index <= size for index in ids):
        return None
    uv = [xyz(rt.meshop.getMapVert(mesh, channel, index))[:2] for index in ids]
    if not all(math.isfinite(value) for point in uv for value in point):
        return None
    return {"channel": channel, "texture_sha256": texture, "uv": uv}


def weights_at(point, triangle):
    ab, ac, offset = sub(triangle[1], triangle[0]), sub(triangle[2], triangle[0]), sub(point, triangle[0])
    aa, bb, cc = dot(ab, ab), dot(ab, ac), dot(ac, ac)
    denominator = aa * cc - bb * bb
    if denominator <= 1e-12 or abs(dot(offset, normalized(cross(ab, ac)))) > 0.005:
        return None
    db, dc = dot(offset, ab), dot(offset, ac)
    v, w = ((cc * db - bb * dc) / denominator, (aa * dc - bb * db) / denominator)
    weights = (1 - v - w, v, w)
    return weights if min(weights) >= -1e-9 else None


class FinishSeams:
    def __init__(self, options):
        ref = options["layout"]
        self.path = Path(ref["path"]).resolve(strict=True)
        data = self.path.read_bytes()
        self.sha = hashlib.sha256(data).hexdigest()
        if options.get("required") is not True or self.sha != ref["sha256"]:
            raise ValueError("Missing or changed approved finish layout")
        doc = json.loads(data.decode("utf-8-sig"))
        layout = doc["finish_layout"]
        self.frame_id = layout["frame_id"]
        self.transform = frame_transform(layout.get("native_to_project", IDENTITY))
        surfaces = {stable_key(row): row for row in layout["surfaces"]}
        zones = {stable_key(row) for row in options.get("zone_refs", layout["zones"])}
        self.targets = {}
        for seam in layout["seam_sets"]:
            if stable_key(seam["zone_ref"]) not in zones:
                continue
            for member in seam["members"]:
                location = stable_key(seam) + (member["id"],)
                locator_key = "/".join(location)
                if locator_key in self.targets:
                    raise ValueError("Ambiguous Max seam member locator key")
                self.targets[locator_key] = (seam, member, surfaces[stable_key(member["surface_ref"])])
        self.rows = []
        self.panels = defaultdict(list)
        self.errors = []
        self.bitmap_cache = {}

    def binding(self, mat):
        ident = key(mat)
        if ident not in self.bitmap_cache:
            self.bitmap_cache[ident] = effective_bitmap(mat)
        return self.bitmap_cache[ident]

    def locators(self, node, field):
        raw = native_metadata(node, field)
        if not raw:
            return {}
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("expected a member locator object")
            return {name: edges for name, edges in value.items() if name in self.targets}
        except ValueError as error:
            self.errors.append({"instance_path": str(node.handle), "field": field, "reason": str(error)})
            return {}

    def capture(self, identity, mesh, vertices, triangles, locators, panel_locators, owner):
        incidence = defaultdict(list)
        for face, triangle in triangles.items():
            ids = triangle["vertex_ids"]
            for corner, (a, b) in enumerate(zip(ids, ids[1:] + ids[:1]), 1):
                incidence[tuple(sorted((a, b)))].append((face, bool(rt.getEdgeVis(mesh, face, corner))))

        # Only join coplanar faces that share a native hidden triangulation diagonal.
        planes = {}
        for face, triangle in triangles.items():
            a, b, c = (vertices[index] for index in triangle["vertex_ids"])
            normal = cross(sub(b, a), sub(c, a))
            if dot(normal, normal) > 0:
                planes[face] = normalized(normal)
        parents = {face: face for face in triangles}

        def polygon(face):
            while parents[face] != face:
                face = parents[face]
            return face

        for users in incidence.values():
            if len(users) != 2:
                continue
            (a, shown_a), (b, shown_b) = users
            if not shown_a and not shown_b and a in planes and b in planes and dot(planes[a], planes[b]) > 0.999999:
                first, second = sorted((polygon(a), polygon(b)))
                parents[second] = first
        polygons = defaultdict(list)
        for face in triangles:
            polygons[polygon(face)].append(face)
        edge_ids = {pair: index for index, pair in enumerate(sorted(incidence), 1)}
        for name, roles in panel_locators.items():
            try:
                role, pair = next(iter(roles.items()))
                if len(roles) != 1 or role not in {"lip_a", "lip_b"} or set(owner) != {"uid", "sub_id"}:
                    raise ValueError("Panel owner needs a stable identity and one lip edge")
                pair = vertex_pair(pair)
                users = incidence[pair]
                if not 1 <= len(users) <= 2 or not all(shown for _, shown in users):
                    raise ValueError("Panel lip is not a visible evaluated edge")
                self.panels[name].append(dict(role=role, instance_path=identity, owner_ref=owner,
                                              pid=edge_ids[pair], vertex_ids=pair,
                                              points_mm=[vertices[index] for index in pair],
                                              face_pids=sorted(face for face, _ in users)))
            except (ValueError, KeyError, TypeError, AttributeError, StopIteration) as error:
                self.errors.append({"instance_path": identity, "member": name, "reason": str(error)})
        for name, roles in locators.items():
            try:
                row = self.member(identity, name, roles, vertices, triangles, incidence, edge_ids, polygon, polygons)
                self.rows.append(row)
            except (ValueError, KeyError, TypeError, ArithmeticError) as error:
                self.errors.append({"instance_path": identity, "member": name, "reason": str(error)})

    def member(self, identity, name, roles, vertices, triangles, incidence, edge_ids, polygon, polygons):
        seam, member, surface = self.targets[name]
        if not isinstance(roles, dict) or set(roles) != set(ROLES):
            raise ValueError("Four evaluated edge vertex pairs are required")
        edges = {}
        for role, pair in roles.items():
            pair = vertex_pair(pair)
            users = incidence[pair]
            faces = sorted({polygon(face) for face, _ in users})
            if len(users) != 2 or len(faces) != 2 or not all(shown for _, shown in users):
                raise ValueError(f"{role} does not identify a visible two-face evaluated edge")
            edges[role] = [dict(pid=edge_ids[pair], vertex_ids=pair, face_pids=faces,
                                points_mm=[vertices[index] for index in pair])]

        face_ids = {face for items in edges.values() for face in items[0]["face_pids"]}
        witnesses = self.witnesses(member, surface, edges, triangles, vertices, polygons)
        return dict(seam_ref={field: seam[field] for field in ("uid", "sub_id")}, member_id=member["id"],
                    instance_path=identity, edges=edges, witnesses=witnesses,
                    face_triangles={str(face): polygons[face] for face in sorted(face_ids)})

    def witnesses(self, member, surface, edges, triangles, vertices, polygons):
        design = member["uv"]
        if design["mode"] == "geometry_only":
            return []
        origin = surface["plane"]
        start, end = member["points_st_mm"]
        direction = [((end[0] - start[0]) * s + (end[1] - start[1]) * t)
                     for s, t in zip(origin["axis_s"], origin["axis_t"])]
        points = {role: sorted(records[0]["points_mm"], key=lambda value: dot(value, direction))
                  for role, records in edges.items()}
        result = []
        for spec in design["witnesses"]:
            lip = spec["lip"]
            bottom = "bottom_" + lip[-1]
            finish = set(edges[lip][0]["face_pids"]) - set(edges[bottom][0]["face_pids"])
            if len(finish) != 1 or spec["side"] != "front":
                continue
            face, = finish
            point = witness_point(points, spec)
            matches = []
            for tri_id in polygons[face]:
                tri = triangles[tri_id]
                mapping = tri.get("finish_mapping")
                weights = weights_at(point, [vertices[idx] for idx in tri["vertex_ids"]])
                if mapping is None or weights is None or tri["front"] is None:
                    continue
                uv = [sum(weight * corner[axis] for weight, corner in zip(weights, mapping["uv"])) for axis in range(2)]
                matches.append(dict(id=spec["id"], face_pid=face, triangle_pid=tri_id, side="front",
                                    material_id=tri["front"], texture_sha256=mapping["texture_sha256"],
                                    point_mm=point, uvq=uv + [1], map_channel=mapping["channel"], mapping="explicit"))
            if matches and all(max(abs(a - b) for a, b in zip(hit["uvq"], matches[0]["uvq"])) <= 1e-8
                               for hit in matches):
                result.append(matches[0])
        return result

    def write(self, writer, version, context):
        if digest(self.path) != self.sha:
            raise ValueError("Approved finish layout changed during export")
        emitted = set()
        for row in self.rows:
            name = "/".join(stable_key(row["seam_ref"]) + (row["member_id"],))
            if self.panels[name]:
                row["panel_edges"] = sorted(self.panels[name], key=lambda panel: (panel["role"], panel["instance_path"]))
            emitted.add(name)
        nodes = writer.scene["organization"]["nodes"]
        for name, panel_edges in self.panels.items():
            if name in emitted or not panel_edges:
                continue
            seam, member, surface = self.targets[name]
            uid, sub_id = stable_key(surface["host_ref"])
            hosts = [path for path, item in nodes.items() if (item.get("uid"), item.get("sub_id")) == (uid, sub_id)]
            if len(hosts) != 1:
                self.errors.append({"member": name, "reason": "Panel edges need a unique approved native host"})
                continue
            self.rows.append(dict(seam_ref={field: seam[field] for field in ("uid", "sub_id")}, member_id=member["id"],
                                  instance_path=hosts[0], edges={}, witnesses=[],
                                  panel_edges=sorted(panel_edges, key=lambda panel: (panel["role"], panel["instance_path"]))))
        path = writer.path.with_name("finish-seams-native.json")
        atomic_json(path, dict(schema="dcc-finish-seams-native/1", host="max", version=version,
                               context=context, model_sha256=writer.start, layout_sha256=self.sha,
                               frame_id=self.frame_id, native_to_project=self.transform,
                               rows=self.rows, errors=self.errors))
        writer.scene["finish_seam_context"] = context
        writer.scene["finish_seam_evidence"] = dict(path=path.name, sha256=digest(path))


def vertex_pair(value):
    if (not isinstance(value, list) or len(value) != 2 or value[0] == value[1]
            or any(type(index) is not int or index <= 0 for index in value)):
        raise ValueError("Invalid evaluated edge vertex pair")
    return tuple(sorted(value))
def aperture_sidecar(writer, nodes, render_visibility):
    """Use saved instance and triangle selectors to measure evaluated geometry."""
    objects = {row["id"]: row for row in writer.scene["objects"]}
    mesh_cache = {}

    def geometry(ident):
        row = objects[ident]
        if render_visibility.get(ident) is not True or not row.get("mesh"):
            raise ValueError(f"Missing visible native aperture geometry: {ident}")
        return row

    def witness(spec):
        ident, face = spec["object"], spec["face"]
        row = geometry(ident)
        if type(face) is not int or face < 1:
            raise ValueError("Invalid evaluated aperture face ID")
        if ident not in mesh_cache:
            reference = writer.scene["meshes"][row["mesh"]]
            source = writer.path.parent / reference["path"]
            if digest(source) != reference["sha256"]:
                raise ValueError("Aperture triangle source changed during the native export")
            with source.open(encoding="utf-8") as stream:
                triangles = (json.loads(line) for line in stream)
                mesh_cache[ident] = {triangle["face"]: triangle["xyz"] for triangle in triangles
                                     if triangle.get("visible") is not False}
        weights = spec.get("barycentric", [1 / 3] * 3)
        if (not isinstance(weights, list) or len(weights) != 3
                or any(type(value) not in (int, float) or not 0 <= value <= 1 for value in weights)
                or not math.isclose(sum(weights), 1, abs_tol=1e-9, rel_tol=0)):
            raise ValueError("Aperture witness weights must locate a point on the evaluated triangle")
        world = [project_point(row["world"], v) for v in mesh_cache[ident][face]]
        point = [sum(weight * vertex[axis] for weight, vertex in zip(weights, world)) for axis in range(3)]
        return {"object": ident, "face": face, "point_mm": point}

    def sweep(spec):
        mode = spec["mode"]
        if mode == "none":
            return {"mode": mode}
        if mode != "slide" or spec.get("axis") not in ("x", "y"):
            raise ValueError("Max aperture export supports fixed and world-axis sliding geometry")
        a, b = spec["interval"]
        if not all(type(value) in (int, float) and math.isfinite(value) for value in (a, b)) or a >= b:
            raise ValueError("Need a finite nonempty approved slide travel interval")
        axis = "xy".index(spec["axis"])
        lo, hi = [point.copy() for point in geometry(spec["leaf"])["bounds_mm"]]
        lo[axis] += a
        hi[axis] += b
        clearances = []
        for ident in spec["obstacles"]:
            other_lo, other_hi = geometry(ident)["bounds_mm"]
            separation = [max(left - other_right, other_left - right)
                          for left, right, other_left, other_right in zip(lo, hi, other_lo, other_hi)]
            distance = math.sqrt(sum(max(0, value) ** 2 for value in separation))
            clearances.append(distance if distance > 0 else max(separation))
        return dict(mode=mode, interval=spec["interval"], complete=True, min_clearance_mm=min(clearances),
                    obstacles=spec["obstacles"], method="Continuous translated native leaf bounds against native obstacle bounds")

    rows = []
    for node in nodes:
        ident = str(node.handle)
        if render_visibility.get(ident) is not True or objects[ident].get("role") not in {"door", "window"}:
            continue
        raw = native_metadata(node, "dcc_aperture_spec")
        if not raw:
            continue
        try:
            spec = json.loads(raw)
            row = {field: spec[field] for field in ("opening", "frame", "support")}
            row["id"] = ident
            row["width"], row["height"] = ([witness(item) for item in spec[axis]] for axis in ("width", "height"))
            row["anchors"] = [[witness(item) for item in pair] for pair in spec["anchors"]]
            row["sweep"] = sweep(spec["sweep"])
            if row["sweep"]["mode"] != "none":
                row["leaf"] = spec["sweep"]["leaf"]
            rows.append(row)
        except (ValueError, KeyError, TypeError, OSError, AttributeError, OverflowError) as error:
            rows.append({"id": ident, "error": str(error)})
    path = writer.path.with_name("apertures-native.json")
    atomic_json(path, {"model_sha256": writer.start, "targets": [row["id"] for row in rows], "rows": rows})
    writer.scene["aperture_evidence"] = {"path": path.name, "sha256": digest(path)}


def organization_instance_handles(node):
    """Filter the DWG Select Similar candidates to real Max instances."""
    ident = str(node.handle)
    try:
        count, output = rt.InstanceMgr.GetInstances(node, pymxs.byref(None))
        candidates = list(output)
        if int(count) != len(candidates) or ident not in {str(n.handle) for n in candidates}:
            raise ValueError("GetInstances returned an incomplete candidate set")
        return {str(n.handle) for n in candidates if str(n.handle) == ident or rt.areNodesInstances(node, n)}
    except (AttributeError, RuntimeError, TypeError, ValueError):
        # Handle interfaces that do not marshal the by-reference node array in pymxs.
        handles = rt.execute(
            "(local source = maxOps.getNodeByHandle " + str(int(ident)) + "; "
            "local candidates = #(); InstanceMgr.GetInstances source &candidates; "
            "for candidate in candidates where "
            "(candidate == source or areNodesInstances source candidate) collect candidate.handle)"
        )
        matched = {str(handle) for handle in handles}
        if ident not in matched:
            raise ValueError("GetInstances did not return the source node")
        return matched


def mesh_node(node, geometry_types):
    # Native TargetObject nodes are transform controls even though Max classifies them as geometry.
    return rt.superClassOf(node) in geometry_types and str(rt.classOf(node)).casefold() != "targetobject"


def organization_snapshot(nodes, geometry_types):
    rows, viewport, render = {}, {}, {}
    instance_peers, instance_errors, errors = {}, {}, []
    render_hidden = bool(rt.rendHidden)

    for node in nodes:
        ident = str(node.handle)
        if ident not in instance_peers:
            try:
                matched = organization_instance_handles(node)
                for handle in matched:
                    instance_peers[handle] = sorted(matched - {handle}, key=int)
            except (AttributeError, RuntimeError, TypeError, ValueError) as error:
                instance_peers[ident] = None
                instance_errors[ident] = str(error)

        def read_field(field, callback):
            try:
                return callback()
            except (AttributeError, RuntimeError, TypeError, ValueError) as error:
                errors.append(dict(id=ident, field=field, reason=str(error)))
                return None

        group_head = read_field("group_head", lambda: bool(rt.isGroupHead(node)))
        group_member = read_field("group_member", lambda: bool(rt.isGroupMember(node)))
        group_open = read_field("group_open", lambda: bool(rt.isOpenGroupHead(node))) if group_head else None
        layer_obj = read_field("layer", lambda: node.INodeLayerProperties.layer)
        layer = read_field("layer", lambda: str(layer_obj.name)) if layer_obj is not None else None
        super_class = rt.superClassOf(node)
        row = dict(
            name=str(node.name),
            kind="group" if group_head else "object" if group_head is False else None,
            parent=str(node.parent.handle) if node.parent else None,
            layer=layer,
            group_head=group_head,
            group_member=group_member,
            group_open=group_open,
            instance_ids=instance_peers[ident],
        )
        # Omit unreadable fields rather than turning absent observations into mismatches.
        for field in ("kind", "layer", "group_head", "group_member"):
            if row[field] is None:
                del row[field]
        if group_head and group_open is None:
            del row["group_open"]

        business_id = read_field("business_id", lambda: rt.getUserPropVal(node, "business_id", asString=True)
                                 or rt.getUserPropVal(node, "space_model_uid", asString=True))
        if business_id:
            row["business_id"] = str(business_id)
        for field in ("uid", "sub_id"):
            value = read_field(field, lambda: native_metadata(node, "space_model_" + field))
            if value:
                row[field] = value
        if ident in instance_errors:
            errors.append(dict(id=ident, field="instance_ids", reason=instance_errors[ident]))
        rows[ident] = row
        viewport[ident] = read_field("saved.viewport", lambda: not bool(node.isHiddenInVpt))

        def saved_render():
            if bool(node.isHidden) and not render_hidden:
                return False
            render_by_layer = bool(node.renderByLayer)
            if render_by_layer and layer_obj is None:
                raise ValueError("Render By Layer has no readable native layer")
            settings = layer_obj if render_by_layer else node
            if not bool(settings.renderable):
                return False
            if super_class == rt.light:
                enabled = prop(node, "on") if str(rt.classOf(node)).casefold() == "vraylight" else prop(node, "enabled")
                return bool(enabled) if enabled is not None else None
            return True

        renderable_node = mesh_node(node, geometry_types) or super_class == rt.light
        render[ident] = read_field("saved.render", saved_render) if renderable_node else None

    return dict(
        schema="dcc-organization-native/1",
        host="max",
        nodes=rows,
        contexts=dict(saved=dict(viewport=viewport, render=render)),
        errors=errors,
    )


def run(output, finish_seams=None, coupling_apertures=False):
    model=Path(str(rt.maxFilePath))/str(rt.maxFileName)
    if not rt.maxFileName or rt.getSaveRequired():raise ValueError("save and reopen model before export")
    factor=1/float(rt.units.decodeValue("1mm"))
    w=Writer(output,model,"3ds Max");result=w.scene;materials={}
    seams = FinishSeams(finish_seams) if finish_seams is not None else None
    version = str(rt.maxVersion())
    seam_context = native_context() if seams else None
    types=[rt.GeometryClass,rt.Shape]
    def eligible(n):
        # Hidden geometry can still cast/render when renderHiddenObjects is enabled.
        hidden=bool(n.isHidden) and not bool(rt.rendHidden)
        return not hidden and (not mesh_node(n, types) or bool(n.renderable))
    nodes=sorted(rt.objects,key=lambda node:int(node.handle))
    result["organization"] = organization_snapshot(nodes, types)
    render_visibility = result["organization"]["contexts"]["saved"]["render"]
    count=len(nodes);native_visible=sum(eligible(x) for x in nodes)
    expected=0;unique_faces={};missing=[];material_keys={};native_defs={}
    for n in nodes:
        ident=str(n.handle);sc=rt.superClassOf(n)
        visible=eligible(n)
        basis=rt.matrix3(1)
        low,high=rt.nodeGetBoundingBox(n,basis)
        m=n.objectTransform
        # MAXScript uses row-vector transforms, shared schema uses column vectors.
        axes=list(map(xyz,[m.row1,m.row2,m.row3,m.row4]))
        matrix=[axes[c][r]*(factor if c==3 else 1) for r in range(3) for c in range(4)]+[0,0,0,1]
        row=dict(id=ident,name=str(n.name),parent=str(n.parent.handle) if n.parent else None,mesh=None,world=matrix,
                 bounds_mm=[[k*factor for k in xyz(x)] for x in (low,high)],visible=visible,materials=[],
                 native_type=str(rt.classOf(n)),**attrs(n))
        if mesh_node(n, types):
            try:mesh=rt.snapshotAsMesh(n)
            except RuntimeError:mesh=None
            if mesh is None:
                result["unsupported"].append(dict(id=ident,reason="evaluated mesh unavailable"))
                missing.append(ident)
            else:
                locators = seams.locators(n, "dcc_finish_seam_edges") if seams else {}
                panel_locators = seams.locators(n, "dcc_finish_seam_panels") if seams else {}
                seam_triangles = {}
                native_count=int(mesh.numfaces)
                if visible:expected+=native_count
                mod_stack=tuple(key(x) for x in n.modifiers)
                source_id=native_defs.setdefault((key(n.baseObject),mod_stack),f"geometry@{ident}")
                # snapshotAsMesh includes the node transform and world-space modifiers.
                # Restore instance-local millimetres; consumers apply row.world once.
                inverse=rt.inverse(m)
                vertices={j:[v*factor for v in xyz(rt.getVert(mesh,j)*inverse)] for j in range(1,int(mesh.numverts)+1)}
                shape=hashlib.sha256()
                for pt in vertices.values():
                    # µm rounding is used for same-definition identification only.
                    # The geometry sidecar preserves native precision.
                    shape.update(struct.pack("<3q",*(round(v*1000) for v in pt)))
                supports_uv=bool(rt.meshop.getMapSupport(mesh,1))
                used=set()
                def triangles():
                    for i in range(1,int(mesh.numfaces)+1):
                        fi=rt.getFace(mesh,i);indices=[int(x) for x in xyz(fi)]
                        shape.update(struct.pack("<3I",*indices))
                        slot=int(rt.getFaceMatID(mesh,i))
                        mat=submat(n.material,slot)
                        mk=None
                        if mat is not None:
                            binding="root" if mat==n.material else str(slot)
                            mk=material_keys.setdefault(key(mat),f"material@{ident}/{binding}")
                        if mk:materials[mk]=mat;used.add(mk)
                        tri=dict(face=i,xyz=[vertices[j] for j in indices],front=mk,back=mk)
                        if supports_uv:
                            mi=rt.meshop.getMapFace(mesh,1,i)
                            tri["uv"]=[xyz(rt.meshop.getMapVert(mesh,1,int(t)))[:2] for t in xyz(mi)]
                        if locators or panel_locators:
                            tri["vertex_ids"] = indices
                            mapping = (triangle_map(mesh, i, seams.binding(effective_submat(n.material, slot, mat)))
                                       if locators else None)
                            if mapping is not None:
                                tri["finish_mapping"] = mapping
                            seam_triangles[i] = tri
                        yield tri
                w.mesh(ident,triangles());row["mesh"]=ident;row["materials"]=sorted(used)
                if (locators or panel_locators) and render_visibility.get(ident) is True:
                    evaluated = {j: project_point(seams.transform, [v * factor for v in xyz(rt.getVert(mesh, j))])
                                 for j in vertices}
                    native_row = result["organization"]["nodes"][ident]
                    owner = {field: native_row[field] for field in ("uid", "sub_id") if field in native_row}
                    seams.capture(ident, mesh, evaluated, seam_triangles, locators, panel_locators, owner)
                geometry_id=source_id+"/"+shape.hexdigest()
                result["meshes"][ident]["native_geometry_id"]=geometry_id
                unique_faces[geometry_id]=native_count
        elif sc==rt.light:
            result["lights"].append(native_light(n, row, factor, render_visibility.get(ident)))
        result["objects"].append(row)
    result["materials"]=[dict(describe(mat),id=mk) for mk,mat in materials.items()]
    if coupling_apertures:
        aperture_sidecar(w, nodes, render_visibility)
    if seams:
        if native_context() != seam_context or rt.getSaveRequired():
            raise ValueError("Max context or source changed during seam export")
        seams.write(w, version, seam_context)
    w.finish(count,expected,native_visible,sum(unique_faces.values()),missing,
             {"host_version":version,"time":str(rt.sliderTime)})

if __name__=="__main__":
    options = os.environ.get("DCC_FINISH_SEAMS")
    run(os.environ["DCC_PREFLIGHT_OUT"], finish_seams=json.loads(options) if options else None,
        coupling_apertures=os.environ.get("DCC_COUPLING_APERTURES") == "1")
