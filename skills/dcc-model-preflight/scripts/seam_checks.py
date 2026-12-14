"""Proof and measurements for the approved commercial finish seam scope."""
import json
import math
from collections import defaultdict
from itertools import combinations

from evidence import FAIL, PASS, UNKNOWN, keys, num, vec
from geometry_checks import cross, dot, mesh_triangles, sub, xyz


RULE = "finish_seams"
NAME = "Three-Plane Setout & Finish Seams"
SCHEMA = "dcc-finish-seams-native/1"
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
ROLES = ("lip_a", "lip_b", "bottom_a", "bottom_b")
BLENDER_JOB_CONTEXT = ("scene", "view_layer", "frame", "engine")
# The existing native mesh sidecar stores float32 vertices in definition millimetres.
MESH_EPS_MM = 0.005
CHECK_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError)


def norm(vector):
    return math.sqrt(dot(vector, vector))


def unit(vector):
    length = norm(vector)
    if not num(length) or length < 1e-10:
        raise ValueError("Degenerate geometric vector")
    return tuple(value / length for value in vector)


def angle(a, b):
    return math.degrees(math.acos(max(-1, min(1, dot(unit(a), unit(b))))))


def lerp(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def vector(value, n, label):
    if not vec(value, n):
        raise ValueError("Invalid coordinates or vector: " + label)
    return value


def limit(value, label, strictly_positive=False):
    if not num(value) or value < 0 or strictly_positive and value == 0:
        raise ValueError("Invalid scalar limit: " + label)
    return value


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing " + label)
    return value


def stable_key(value):
    return text(value["uid"], "uid"), text(value["sub_id"], "sub_id")


def unique(rows, identify, label):
    if not isinstance(rows, list):
        raise ValueError("Missing list: " + label)
    out = {}
    for row in rows:
        uid = identify(row)
        if uid in out:
            raise ValueError(f"Duplicate {label}: {uid}")
        out[uid] = row
    return out


def frame_transform(value):
    vector(value, 16, "native_to_project")
    axes = [value[0:3], value[4:7], value[8:11]]
    if value[12:16] != [0, 0, 0, 1] or not orthonormal(*axes):
        raise ValueError("Native-to-project transform must be a right-handed rigid matrix")
    return value


def orthonormal(s, t, normal):
    return (all(abs(norm(axis) - 1) < 1e-7 for axis in (s, t, normal))
            and norm(sub(cross(s, t), normal)) < 1e-7)


def approval(row, evidence, fields):
    if row.get("status") != "confirmed":
        raise ValueError(f"Missing confirmed status: {stable_key(row)}")
    refs = row.get("evidence_refs")
    if not isinstance(refs, list) or not refs or any(ref not in evidence for ref in refs):
        raise ValueError(f"Missing confirmed evidence source: {stable_key(row)}")
    annotations = row.get("field_evidence", [])
    if not isinstance(annotations, list):
        raise ValueError(f"Invalid field-level evidence annotations: {stable_key(row)}")
    seen = set()
    for annotation in annotations:
        pointer = annotation["pointer"]
        if (not isinstance(pointer, str) or pointer in seen or
                (pointer and not pointer.startswith("/"))):
            raise ValueError(f"Invalid or duplicate field evidence pointer: {stable_key(row)}")
        seen.add(pointer)
        root = pointer.split("/", 2)[1] if pointer else ""
        if pointer and root.replace("~1", "/").replace("~0", "~") not in fields:
            continue
        refs = annotation.get("evidence_refs")
        if (annotation.get("status") != "confirmed" or not isinstance(refs, list)
                or not refs or any(ref not in evidence for ref in refs)):
            raise ValueError(f"Mandatory finish-seam field pending verification: {stable_key(row)} {pointer}")


def read_scope(scene, audit):
    if audit is None or "finish_seams" not in audit.doc:
        raise ValueError("Missing approved finish-seam scope bound to current audit")
    expected = audit.doc["finish_seams"]
    if expected.get("required") is not True:
        raise ValueError("Finish-seam scope must declare required=true")
    layout_path = audit.files.check(expected["layout"])
    doc = audit.files.document(layout_path)
    revision = text(doc.get("approved_revision"), "approved_revision")
    frame = doc["frame"]
    frame_id = text(frame.get("id"), "project frame id")
    if (doc.get("schema") != "space-model/v0" or
            (frame.get("unit"), frame.get("handedness"), frame.get("up_axis"), frame.get("status"))
            != ("mm", "right", "+Z", "confirmed") or
            expected.get("approved_revision", revision) != revision):
        raise ValueError("Approved layout schema, frame, units, or revision mismatch")
    layout = doc["finish_layout"]
    if layout.get("frame_id") != frame_id:
        raise ValueError("Finish layout is not bound to approved project frame")
    evidence = keys(doc["evidence"])
    zones = unique(layout["zones"], stable_key, "zone")
    selected = set(unique(expected["zone_refs"], stable_key, "approved zone_refs")) if "zone_refs" in expected else set(zones)
    if not selected or not selected <= zones.keys():
        raise ValueError("No valid approved finish-seam zones")
    for zone_key in selected:
        approval(zones[zone_key], evidence, {"level_uid", "room_refs", "surface_refs"})
    all_seams = unique(layout["seam_sets"], stable_key, "seam_set")
    if any(stable_key(seam["zone_ref"]) not in zones for seam in all_seams.values()):
        raise ValueError("Seam set references nonexistent finish zone")
    seams = {key: seam for key, seam in all_seams.items() if stable_key(seam["zone_ref"]) in selected}
    if {stable_key(seam["zone_ref"]) for seam in seams.values()} != selected:
        raise ValueError("Approved zone lacks verifiable seam sets")
    surfaces = unique(layout["surfaces"], stable_key, "surface")
    selected_surfaces = {ref for zone_key in selected
                         for ref in unique(zones[zone_key]["surface_refs"], stable_key, "zone surface_ref")}
    if not selected_surfaces or not selected_surfaces <= surfaces.keys():
        raise ValueError("Zone surface references missing")
    keepouts = [row for row in unique(layout["keepouts"], stable_key, "keepout").values()
                if stable_key(row["surface_ref"]) in selected_surfaces]
    host_label = str(scene.data["host"]).lower()
    if host_label.startswith("sketchup "):
        host = "su"
    elif host_label == "3ds max":
        host = "max"
    elif host_label == "blender":
        host = "blender"
    else:
        raise ValueError("Current host does not support native finish-seam checks")
    if "finish_seam_evidence" not in scene.data:
        raise ValueError("Missing native finish-seam sidecar for current model")
    native_path = scene.files.check(scene.data["finish_seam_evidence"])
    native = scene.files.document(native_path)
    transform = frame_transform(layout.get("native_to_project", IDENTITY))
    if (native.get("schema"), native.get("host"), native.get("model_sha256"), native.get("layout_sha256"),
            native.get("frame_id"), native.get("native_to_project")) != (
            SCHEMA, host, scene.sha, audit.files.checked[layout_path], frame_id, transform):
        raise ValueError("Native seam sidecar host, model, approved layout, or transform version mismatch")
    native_version = text(native.get("version"), "native host version")
    expected_version = host_label.removeprefix("sketchup ") if host == "su" else scene.data.get("host_version")
    context = native.get("context")
    if native_version.lower() != text(expected_version, "scene host version").lower():
        raise ValueError("Native sidecar host or version disagrees with scene dump")
    if host == "max" and (
            not isinstance(context, dict) or context != scene.data.get("finish_seam_context")
            or type(context.get("frame_ticks")) is not int
            or not isinstance(context.get("renderer_class"), str) or not context["renderer_class"].strip()):
        raise ValueError("Max native seam sidecar frame or renderer disagrees with scene evaluation context")
    if host == "blender" and (
            not isinstance(context, dict) or context != scene.data.get("finish_seam_context")
            or set(context) != set(BLENDER_JOB_CONTEXT) | {"subframe", "depsgraph_mode", "render_equivalent"}
            or any(not isinstance(context[field], str) or not context[field].strip()
                   for field in ("scene", "view_layer", "engine"))
            or type(context["frame"]) is not int
            or not num(context["subframe"]) or not 0 <= context["subframe"] < 1
            or context["depsgraph_mode"] not in {"VIEWPORT", "RENDER"}
            or type(context["render_equivalent"]) is not bool
            or any(field in scene.data and scene.data[field] != context[field] for field in context)):
        raise ValueError("Blender native seam sidecar scene or evaluation context disagrees with scene readback")
    observed = unique(native["rows"], lambda row: (*stable_key(row["seam_ref"]), text(row["member_id"], "member_id")), "native seam member")
    members = {key: keys(seam["members"]) for key, seam in seams.items()}
    needed = {(*key, mid) for key, rows in members.items() for mid in rows}
    if observed.keys() - needed:
        raise ValueError("Native sidecar contains seam members outside approved scope")
    source = {"path": str(native_path), "sha256": scene.files.checked[native_path],
              "layout_path": str(layout_path), "layout_sha256": audit.files.checked[layout_path],
              "approved_revision": revision, "frame_id": frame_id}
    if host != "su":
        source.update(host=host, context=context)
    return zones, surfaces, seams, members, keepouts, observed, evidence, transform, source


def on_triangle(point, triangle):
    a, b, c = triangle
    ba, ca, pa = sub(b, a), sub(c, a), sub(point, a)
    normal = cross(ba, ca)
    doubled_area = norm(normal)
    if doubled_area < 1e-10 or abs(dot(pa, normal)) > MESH_EPS_MM * doubled_area:
        return False
    orientation = tuple(dot(cross(sub(end, start), sub(point, start)), normal)
                        for start, end in ((a, b), (b, c), (c, a)))
    return all(signed >= -MESH_EPS_MM * doubled_area * norm(sub(end, start))
               for signed, start, end in zip(orientation, (a, b, c), (b, c, a)))


def surface_plane(row):
    plane = row["plane"]
    origin = vector(plane["origin_mm"], 3, "surface origin")
    s, t, n = [vector(plane[field], 3, "surface plane axis") for field in ("axis_s", "axis_t", "normal")]
    if not orthonormal(s, t, n):
        raise ValueError("Surface axes and normal must form an orthonormal right-handed basis")
    return origin, s, t, n


def on_plane(plane, point):
    s, t = vector(point, 2, "surface local mm coordinates")
    origin, axis_s, axis_t, _ = plane
    return tuple(x + s * v + t * w for x, v, w in zip(origin, axis_s, axis_t))


def st(plane, point):
    local = sub(point, plane[0])
    return dot(local, plane[1]), dot(local, plane[2])


def tolerances(record):
    values = {key: limit(record[key], key) for key in
              ("line_mm", "station_mm", "direction_deg", "min_coverage_ratio",
               "width_mm", "depth_mm", "elevation_mm")}
    if not 0 < values["min_coverage_ratio"] <= 1 or values["direction_deg"] > 90:
        raise ValueError("Invalid direction or coverage ratio tolerance")
    return values


def project_station(point, origin, bearing):
    return dot(sub(point, origin), bearing)


def check_edges(row, faces, start, bearing, minimum_face_id=1):
    if set(row["edges"]) != set(ROLES):
        raise ValueError("Missing lip or groove bottom edge role")
    observed = {}
    edge_ids = set()
    neighbors = {}
    for role in ROLES:
        segments = row["edges"][role]
        if not isinstance(segments, list) or len(segments) != 1:
            raise ValueError("Host criterion requires four locatable straight groove edges")
        edge = segments[0]
        pid, adjacent, points = edge["pid"], edge["face_pids"], edge["points_mm"]
        if (type(pid) is not int or pid <= 0 or pid in edge_ids or not isinstance(adjacent, list)
                or len(adjacent) != 2 or any(type(face) is not int or face < minimum_face_id for face in adjacent)
                or len(set(adjacent)) != 2 or not isinstance(points, list)
                or len(points) != 2 or not all(vec(point, 3) for point in points)):
            raise ValueError("Invalid seam edge entity or adjacent faces: " + role)
        edge_ids.add(pid)
        for face in adjacent:
            if not all(any(on_triangle(point, tri) for tri in faces.get(face, ()))
                       for point in (*points, lerp(*points, 0.5))):
                raise ValueError("Seam edge does not lie on native adjacent face: " + role)
        observed[role] = sorted(points, key=lambda point: project_station(point, start, bearing))
        neighbors[role] = set(adjacent)
    a_side = neighbors["lip_a"] & neighbors["bottom_a"]
    b_side = neighbors["lip_b"] & neighbors["bottom_b"]
    base = neighbors["bottom_a"] & neighbors["bottom_b"]
    union = set().union(*neighbors.values())
    if any(len(group) != 1 for group in (a_side, b_side, base)) or len(union) != 5:
        raise ValueError("Four edges do not form a verifiable reveal-groove topology")
    return observed, {"lip_a": next(iter(neighbors["lip_a"] - a_side)),
                      "lip_b": next(iter(neighbors["lip_b"] - b_side))}


def geometry_metrics(edges, plane, start, end, profile, limits, surface):
    lip_a, lip_b, bottom_a, bottom_b = (edges[key] for key in ROLES)
    center = tuple(lerp(a, b, 0.5) for a, b in zip(lip_a, lip_b))
    bearing, length = unit(sub(end, start)), norm(sub(end, start))
    across = unit(cross(plane[3], bearing))
    span = [project_station(point, start, bearing) for point in center]
    coverage = [max(0.0, min(length, b) - max(0.0, a)) / length
                for a, b in ([project_station(point, start, bearing) for point in points]
                             for points in edges.values())]
    signed_width = [dot(sub(b, a), across) for a, b in zip(lip_a, lip_b)]
    width = [abs(value) for value in signed_width]
    lip_to_bottom = [sub(a, b) for lips, bottoms in ((lip_a, bottom_a), (lip_b, bottom_b))
                     for a, b in zip(lips, bottoms)]
    depth = [dot(delta, plane[3]) for delta in lip_to_bottom]
    target_width = limit(profile["width_mm"], "approved seam width", strictly_positive=True)
    target_depth = limit(profile["depth_mm"], "approved seam depth", strictly_positive=True)
    slope = [abs(dot(sub(point, plane[0]), plane[3])) for point in (*lip_a, *lip_b)]
    height = "ffl_z_mm" if surface["role"] == "floor" else "ceiling_finish_z_mm" if surface["role"] == "ceiling" else None
    if height is not None and height in surface and surface[height] is not None:
        if not num(surface[height]):
            raise ValueError("Invalid approved finish elevation")
        slope.extend(abs(point[2] - surface[height]) for point in center)
    tests = {
        "line_offset_mm": (max(norm(cross(sub(point, start), bearing)) for point in center), limits["line_mm"]),
        "direction_error_deg": (max(angle(sub(points[1], points[0]), bearing) for points in edges.values()),
                                limits["direction_deg"]),
        "width_error_mm": (max(abs(w - target_width) for w in width), limits["width_mm"]),
        "depth_error_mm": (max(abs(d - target_depth) for d in depth), limits["depth_mm"]),
        "elevation_error_mm": (max(slope), limits["elevation_mm"]),
        "profile_end_offset_mm": (max(abs(dot(delta, bearing)) for delta in
                                      (*lip_to_bottom, *[sub(a, b) for a, b in zip(lip_a, lip_b)])),
                                 limits["station_mm"]),
    }
    failures = [key for key, (measured, maximum) in tests.items() if measured > maximum]
    if min(coverage) < limits["min_coverage_ratio"]:
        failures.append("coverage_ratio")
    if min(depth) <= 0 or signed_width[0] * signed_width[1] <= 0:
        failures.append("physical_groove")
    metric = {name: measured for name, (measured, _) in tests.items()}
    metric.update(width_mm=width, depth_mm=depth, coverage_ratio=min(coverage), interval_mm=span,
                  limits=limits)
    return center, metric, failures


def phase_delta(actual, expected, wrap):
    differences = sub(actual, expected)
    if wrap == "repeat":
        differences = tuple(value - round(value) for value in differences)
    return max(abs(value) for value in differences)


def gradients(points, coords):
    if len(points) < 3:
        raise ValueError("UV orientation and scale require at least three witness points")
    first = points[0]
    vectors = [sub(point, first) for point in points]
    i, j = max(combinations(range(1, len(points)), 2),
               key=lambda pair: abs(determinant(vectors[pair[0]], vectors[pair[1]])))
    a, b = vectors[i], vectors[j]
    area = determinant(a, b)
    if abs(area) <= MESH_EPS_MM ** 2:
        raise ValueError("UV orientation and scale require non-collinear witness points")
    return tuple(((da * b[1] - db * a[1]) / area, (a[0] * db - b[0] * da) / area)
                 for da, db in zip(sub(coords[i], coords[0]), sub(coords[j], coords[0])))


def determinant(a, b):
    return a[0] * b[1] - a[1] * b[0]


def face_orientation(obj, triangle, normal, side, allow_mirror):
    world = vector(obj["world"], 16, "instance transform")
    orientation = dot(cross(world[0:3], world[4:7]), world[8:11])
    if abs(orientation) < 1e-10 or (orientation < 0 and not allow_mirror):
        raise ValueError("Degenerate or unapproved mirrored instance UV")
    facing = dot(unit(cross(sub(triangle[1], triangle[0]), sub(triangle[2], triangle[0]))), normal)
    if orientation < 0:
        facing = -facing
    if (facing if side == "front" else -facing) < 0.999:
        raise ValueError("UV witness point is not on approved visible finish side")


def su_face_sample(scene, obj, observed, face_pid, side):
    visible, raw, effective = scene.su_face_bindings(obj)[face_pid]
    side_index = 0 if side == "front" else 1
    material_id = effective[side_index]
    if (not visible or material_id is None or material_id != observed.get("material_id")
            or raw[side_index] != material_id or observed.get("mapping") not in ("default", "positioned")):
        raise ValueError("UV witness point lacks valid direct texture mapping on visible side")
    material = scene.su_materials()[material_id]
    texture_hash = text(observed.get("texture_sha256"), "native effective texture SHA")
    matching = [texture for texture in material["textures"] if texture.get("sha256") == texture_hash]
    if len(matching) != 1:
        raise ValueError("UV witness point native texture binding is ambiguous")
    scene.files.check(matching[0])
    return texture_hash


def triangle_weights(point, triangle):
    a, b, c = triangle
    ab, ac, ap = sub(b, a), sub(c, a), sub(point, a)
    normal = cross(ab, ac)
    area_sq = dot(normal, normal)
    if area_sq < 1e-20:
        raise ValueError("Evaluated triangle at witness point is degenerate")
    wb = dot(cross(ap, ac), normal) / area_sq
    wc = dot(cross(ab, ap), normal) / area_sq
    return 1.0 - wb - wc, wb, wc


def blender_mapping_corners(mapping, observed):
    layer = text(mapping.get("uv_layer"), "Blender effective UV layer")
    path = mapping.get("node_path")
    if (layer != observed.get("uv_layer") or not isinstance(path, list) or len(path) not in (4, 5)
            or any(not isinstance(node, str) or not node.strip() for node in path)
            or path != observed.get("node_path")):
        raise ValueError("Blender UV witness disagrees with effective UV layer or node path")
    source, transform = mapping.get("source_uv"), mapping.get("point_mapping")
    if (not isinstance(source, list) or len(source) != 3 or not all(vec(uv, 2) for uv in source)
            or not isinstance(transform, dict) or set(transform) != {"location", "rotation", "scale"}):
        raise ValueError("Blender effective mapping lacks native face corners or POINT mapping inputs")
    location, rotation, scale = (tuple(vector(transform[name], 3, f"Blender Mapping {name}"))
                                 for name in ("location", "rotation", "scale"))
    if len(path) == 4 and (location != (0, 0, 0) or rotation != (0, 0, 0) or scale != (1, 1, 1)):
        raise ValueError("Blender direct UV input lacks corresponding Mapping node transform")
    expected = []
    for u, v in source:
        point = [u * scale[0], v * scale[1], 0]
        for axis, radians in enumerate(rotation):
            a, b = (axis + 1) % 3, (axis + 2) % 3
            cosine, sine = math.cos(radians), math.sin(radians)
            point[a], point[b] = cosine * point[a] - sine * point[b], sine * point[a] + cosine * point[b]
        expected.append([point[axis] + location[axis] for axis in range(2)])
    return expected


def evaluated_face_sample(scene, observed, point, triangles, raw_faces, side, host):
    label = "Max" if host == "max" else "Blender"
    raw_id = observed.get("triangle_pid")
    if type(raw_id) is not int or raw_id not in raw_faces:
        raise ValueError(f"{label} UV witness lacks evaluated triangle or triangle does not belong to finish face")
    triangle, raw = triangles[raw_id]
    if not on_triangle(point, triangle):
        raise ValueError(f"{label} UV witness point is not inside reported evaluated triangle")
    mapping = raw.get("finish_mapping")
    if observed.get("mapping") != "explicit" or not isinstance(mapping, dict):
        raise ValueError(f"{label} UV witness lacks effective mapping source")
    if host == "max" and (type(mapping.get("channel")) is not int or mapping["channel"] <= 0
                          or type(observed.get("map_channel")) is not int or mapping["channel"] != observed["map_channel"]):
        raise ValueError("Max UV witness lacks effective map channel")
    mat_id = text(raw.get(side), f"{label} evaluated face material")
    if (mat_id != observed.get("material_id") or raw.get(side + "_visible", side == "front") is not True):
        raise ValueError(f"{label} UV witness effective material on finish side disagrees")
    texture = text(mapping.get("texture_sha256"), f"{label} effective texture SHA")
    if texture != observed.get("texture_sha256"):
        raise ValueError(f"{label} UV witness effective texture binding disagrees")
    mat = next((record for record in scene.data.get("materials", []) if record.get("id") == mat_id), {})
    assets = [ref for ref in mat.get("textures", []) if ref.get("sha256") == texture]
    if not assets:
        raise ValueError(f"{label} effective texture missing in current material readback")
    for asset in assets:
        scene.files.check(asset)
    corners = mapping.get("uv")
    if not isinstance(corners, list) or len(corners) != 3 or not all(vec(uv, 2) for uv in corners):
        raise ValueError(f"{label} effective mapping lacks three native corners")
    if host == "blender":
        expected = blender_mapping_corners(mapping, observed)
        if any(not math.isclose(actual, value, abs_tol=5e-6, rel_tol=1e-7)
               for corner, computed in zip(corners, expected) for actual, value in zip(corner, computed)):
            raise ValueError("Blender effective mapping disagrees with native face corners and POINT node inputs")
    weights = triangle_weights(point, triangle)
    actual = [sum(weight * uv[axis] for weight, uv in zip(weights, corners)) for axis in range(2)]
    u, v, q = vector(observed["uvq"], 3, f"{label} UVQ")
    if q != 1 or max(abs(left - right) for left, right in zip(actual, (u, v))) > 1e-6:
        raise ValueError(f"{label} UV witness disagrees with native corner interpolation")
    return texture, triangle


def witness_point(edges, witness):
    lip = witness["lip"]
    if lip not in ("lip_a", "lip_b"):
        raise ValueError("UV witness must reference a valid seam lip")
    edge = edges[lip]
    other = edges["lip_b" if lip == "lip_a" else "lip_a"]
    station = limit(witness["station_mm"], "UV witness station")
    inset = limit(witness["inset_mm"], "UV in-plane inset", strictly_positive=True)
    lengths = (norm(sub(*edge)), norm(sub(*other)))
    if min(lengths) <= MESH_EPS_MM or station > min(lengths) + MESH_EPS_MM:
        raise ValueError("UV witness exceeds actual seam lip span")
    origin, opposite = (lerp(*points, min(station / length, 1))
                        for points, length in zip((edge, other), lengths))
    away = unit(sub(origin, opposite))
    return tuple(p + inset * a for p, a in zip(origin, away))


def evaluate_uv(scene, obj, row, design, limits, edges, finish_faces, triangles, plane, evaluated_faces=None, host=None):
    mode = design["mode"]
    if mode == "geometry_only":
        if row["witnesses"]:
            raise ValueError("Native UV witnesses exceed geometry-only scope")
        return {}, [], None
    if mode not in ("align_to_joint", "continuous", "approved_break"):
        raise ValueError("Unknown approved UV seam mode")
    wrap = design["wrap"]
    allow_mirror = design["allow_mirror"]
    if wrap not in ("repeat", "absolute") or type(allow_mirror) is not bool:
        raise ValueError("Missing UV wrap or allow_mirror policy")
    repeats = vector(design["repeat_mm"], 2, "UV repeat_mm")
    if min(repeats) <= 0:
        raise ValueError("UV repeat_mm must be positive")
    phase_limit, direction_limit, scale_limit = [
        limit(limits[key], key) for key in ("uv_phase_cycles", "uv_direction_deg", "uv_scale_ratio")
    ]
    wanted = keys(design["witnesses"])
    actual = keys(row["witnesses"])
    if actual.keys() != wanted.keys() or len(wanted) < 3:
        raise ValueError("Native UV witnesses disagree with approved scope")
    if {witness["lip"] for witness in wanted.values()} != {"lip_a", "lip_b"}:
        raise ValueError("UV witnesses must cover both seam lips")
    samples = []
    for uid, witness in wanted.items():
        observed = actual[uid]
        side = witness["side"]
        face_pid = finish_faces[witness["lip"]]
        point = vector(observed["point_mm"], 3, "UV witness measured point")
        if (side not in ("front", "back") or observed.get("side") != side
                or observed.get("face_pid") != face_pid
                or norm(sub(point, witness_point(edges, witness))) > MESH_EPS_MM):
            raise ValueError(f"UV witness position, face, or visible side mismatch: {uid}")
        if evaluated_faces is not None:
            texture, triangle = evaluated_face_sample(scene, observed, point, evaluated_faces[0],
                                                       evaluated_faces[1][face_pid], side, host)
            face_orientation(obj, triangle, plane[3], side, allow_mirror)
        else:
            triangle = next((tri for tri in triangles[face_pid] if on_triangle(point, tri)), None)
            if triangle is None:
                raise ValueError(f"UV witness point not inside native finish face: {uid}")
            face_orientation(obj, triangle, plane[3], side, allow_mirror)
            texture = su_face_sample(scene, obj, observed, face_pid, side)
        u, v, q = vector(observed["uvq"], 3, "UVQ")
        if q == 0 or not all(num(value) for value in (u / q, v / q)):
            raise ValueError(f"Invalid UV witness Q or normalized UV: {uid}")
        expected = vector(witness["expected_uv"], 2, "approved witness UV")
        sample = {"id": uid, "point_mm": point, "face_pid": face_pid, "side": side,
                  "texture_sha256": texture, "uvq": observed["uvq"], "uv": [u / q, v / q],
                  "expected_uv": expected}
        if host == "max":
            sample.update(triangle_pid=observed["triangle_pid"], map_channel=observed["map_channel"])
        elif host == "blender":
            sample.update(triangle_pid=observed["triangle_pid"], uv_layer=observed["uv_layer"], node_path=observed["node_path"])
        samples.append((witness["lip"], st(plane, point), sample))
    settings = (wrap, allow_mirror, repeats, phase_limit, direction_limit, scale_limit,
                design.get("texture_sha256"), plane)
    if mode == "approved_break":
        metrics, defects = {}, []
        for lip in ("lip_a", "lip_b"):
            chart_samples = [sample for sample in samples if sample[0] == lip]
            metric, failures, _ = evaluate_chart(chart_samples, *settings)
            metrics[lip] = metric
            defects.extend(f"{lip}/{failure}" for failure in failures)
        return {"phase_error_cycles": max(m["phase_error_cycles"] for m in metrics.values()),
                "lips": metrics}, defects, None
    return evaluate_chart(samples, *settings)


def evaluate_chart(samples, wrap, allow_mirror, repeats, phase_limit, direction_limit, scale_limit,
                   approved_texture, plane):
    points = [point for _, point, _ in samples]
    locations = [location for _, _, location in samples]
    textures = {location["texture_sha256"] for location in locations}
    if len(textures) != 1 or (approved_texture is not None and approved_texture not in textures):
        raise ValueError("Native effective texture disagrees with approved surface texture")
    texture = next(iter(textures))
    expected = [location["expected_uv"] for location in locations]
    measured = [location["uv"] for location in locations]
    desired = gradients(points, expected)
    found = gradients(points, measured)
    phase = max(phase_delta(a, b, wrap) for a, b in zip(measured, expected))
    mirrored = determinant(*desired) * determinant(*found) < 0
    if min(abs(determinant(*desired)), abs(determinant(*found))) <= 1e-15:
        raise ValueError("Degenerate 2D UV sample or actual mapping")
    for gradient, repeat in zip(desired, repeats):
        if abs(norm(gradient) * repeat - 1) > scale_limit + 1e-8:
            raise ValueError("Approved UV witnesses disagree with texture repeat_mm")
    def predict(point, first, mapping):
        delta = sub(point, points[0])
        return tuple(value + dot(gradient, delta) for value, gradient in zip(first, mapping))
    residual = max(phase_delta(predict(point, measured[0], found), uv, "absolute")
                   for point, uv in zip(points, measured))
    direction = max(angle(a, b) for a, b in zip(desired, found))
    scale = max(abs(norm(gradient) * repeat - 1) for gradient, repeat in zip(found, repeats))
    tests = {"phase_error_cycles": (phase, phase_limit), "direction_error_deg": (direction, direction_limit),
             "scale_error_ratio": (scale, scale_limit), "affine_error_cycles": (residual, phase_limit)}
    failed = [key for key, (actual, threshold) in tests.items() if actual > threshold + 1e-8]
    if mirrored and not allow_mirror:
        failed.append("mirror")
    metric = {name: value for name, (value, _) in tests.items()}
    metric.update(texture_sha256=texture, mirrored=mirrored, witnesses=locations,
                  limits={name: threshold for name, (_, threshold) in tests.items()})
    chart = {"texture_sha256": texture, "wrap": wrap, "phase_limit": phase_limit,
             "at": lambda p: predict(st(plane, p), measured[0], found)}
    return metric, failed, chart


def pair_metrics(pair, members, limit_station):
    origin = vector(pair["origin_mm"], 3, "fold origin")
    axis = vector(pair["axis"], 3, "fold station axis")
    if abs(norm(axis) - 1) > 1e-7:
        raise ValueError("Fold station axis must be a unit vector")
    seq = {"start": 0, "end": 1}
    lo, hi = vector(pair["station_range_mm"], 2, "approved fold station range")
    if lo >= hi or not num(pair["expected_offset_mm"]):
        raise ValueError("Invalid approved fold station range or offset")
    endpoints = [members[pair[role + "_member_id"]]["center"][seq[pair[role + "_end"]]] for role in ("a", "b")]
    values = [project_station(point, origin, axis) for point in endpoints]
    offsets = [norm(cross(sub(point, origin), axis)) for point in endpoints]
    station_delta = values[1] - values[0] - pair["expected_offset_mm"]
    outside = max(0, lo - min(values), max(values) - hi)
    geometry = {"station_delta_mm": station_delta, "station_mm": values, "fold_offset_mm": offsets,
                "outside_interval_mm": outside, "limit_mm": limit_station,
                "approved_offset_mm": pair["expected_offset_mm"]}
    failed = any(offset > limit_station for offset in (abs(station_delta), *offsets, outside))
    return geometry, ["fold station or junction deviation"] if failed else [], endpoints


def segment_distance(point, a, b):
    direction = sub(b, a)
    length_squared = dot(direction, direction)
    if length_squared == 0:
        return norm(sub(point, a))
    t = max(0, min(1, dot(sub(point, a), direction) / length_squared))
    return norm(sub(point, lerp(a, b, t)))


def polygon_segments(points):
    return list(zip(points, points[1:] + points[:1])) if len(points) > 1 else [(points[0], points[0])]


def inside(point, polygon):
    x, y = point
    crossings = sum((a[1] > y) != (b[1] > y) and
                    x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                    for a, b in polygon_segments(polygon))
    return crossings % 2 == 1


def segments_cross(a, b, c, d):
    ab, cd = sub(b, a), sub(d, c)
    f = determinant(ab, sub(c, a)) * determinant(ab, sub(d, a))
    g = determinant(cd, sub(a, c)) * determinant(cd, sub(b, c))
    return f < 0 and g < 0


def keepout_clearance(row, plane, edges):
    if ("point_st_mm" in row) == ("footprint_st_mm" in row):
        raise ValueError("Keepout must specify exactly one of point_st_mm or footprint_st_mm")
    points = row.get("footprint_st_mm", [row.get("point_st_mm")])
    if (not isinstance(points, list) or len(points) < (3 if "footprint_st_mm" in row else 1)
            or not all(vec(point, 2) for point in points)):
        raise ValueError("Invalid approved keepout point or footprint")
    a, b = edges["lip_a"], edges["lip_b"]
    groove = [st(plane, point) for point in (*a, *reversed(b))]
    left, right = polygon_segments(points), polygon_segments(groove)
    if (inside(points[0], groove) or inside(groove[0], points) or
            any(segments_cross(*one, *two) for one in left for two in right)):
        return 0
    return min([segment_distance(point, *edge) for point in points for edge in right] +
               [segment_distance(point, *edge) for point in groove for edge in left])


def summary(rows, scope_count, coverage_error=None):
    failed = [row for row in rows if row["status"] == FAIL]
    unknown = [row for row in rows if row["status"] == UNKNOWN]
    def status(selected):
        states = {row["status"] for row in selected}
        if FAIL in states:
            return FAIL
        return UNKNOWN if UNKNOWN in states or coverage_error else PASS
    uv_rows = [row for row in rows if row["kind"] == "uv"]
    return {
        "name": NAME, "status": status(rows), "scope_count": scope_count,
        "geometry_status": status(row for row in rows if row["kind"] == "geometry"),
        "uv_status": status(uv_rows) if uv_rows or coverage_error else "N/A",
        "coverage_error": coverage_error or (unknown[0]["reason"] if unknown else None),
        "verified_rows": len(rows) - len(failed) - len(unknown), "failures": failed, "rows": rows,
    }, failed + unknown


def record(rows, key, kind, objects, source, *, point=None, metric=None, failed=(), error=None):
    rows.append({"inspection_key": key, "kind": kind, "status": UNKNOWN if error else FAIL if failed else PASS,
                 "priority": "P0", "objects": objects, "position_mm": list(point) if point is not None else None,
                 "source": source,
                 "metric": metric or {}, "reason": error or ", ".join(failed) or "Within approved tolerances"})


def is_native_descendant(scene, path, host_path):
    visited = set()
    while path is not None and path not in visited:
        if path == host_path:
            return True
        visited.add(path)
        path = scene.objects[path].get("parent")
    return False


def read_evaluated_triangles(scene, obj, transform, host):
    label = "Max" if host == "max" else "Blender"
    mesh = scene.meshes[str(obj["mesh"])]
    if mesh["format"] != "jsonl-triangles-v1":
        raise ValueError(f"{label} finish seam lacks evaluated snapshot triangle sidecar")
    triangles, vertices, edges = {}, {}, defaultdict(set)
    loop_vertices, edge_ids, edge_pairs = {}, {}, {}
    with scene.files.check(mesh).open(encoding="utf-8-sig") as stream:
        for line in stream:
            raw = json.loads(line)
            if raw.get("visible") is False:
                continue
            minimum_id = 0 if host == "blender" else 1
            face = raw.get("triangle_pid") if host == "blender" else raw["face"]
            ids = raw.get("vertex_ids")
            if (type(face) is not int or face < minimum_id or face in triangles
                    or not isinstance(ids, list) or len(ids) != 3
                    or any(type(idx) is not int or idx <= 0 for idx in ids) or len(set(ids)) != 3):
                raise ValueError(f"{label} snapshot triangle or vertex ID missing, duplicate, or degenerate")
            points = tuple(xyz(transform, list(xyz(obj["world"], point))) for point in raw["xyz"])
            triangles[face] = (points, raw)
            for idx, point in zip(ids, points):
                if norm(sub(vertices.setdefault(idx, point), point)) > MESH_EPS_MM:
                    raise ValueError(f"{label} snapshot shared vertex positions disagree")
            pairs = [tuple(sorted(pair)) for pair in zip(ids, ids[1:] + ids[:1])]
            for pair in pairs:
                edges[pair].add(face)
            if host == "blender":
                polygon, loops, native_edges = raw["face"], raw.get("loop_ids"), raw.get("edge_ids")
                if (type(polygon) is not int or polygon < 0 or not isinstance(loops, list) or len(loops) != 3
                        or any(type(loop) is not int or loop < 0 for loop in loops) or len(set(loops)) != 3
                        or not isinstance(native_edges, list) or len(native_edges) != 3):
                    raise ValueError("Blender evaluated triangle lacks native polygon, loop, or edge IDs")
                for loop, vertex in zip(loops, ids):
                    if loop_vertices.setdefault(loop, (polygon, vertex)) != (polygon, vertex):
                        raise ValueError("Blender evaluated loop polygon or vertex ownership disagrees")
                for pair, edge in zip(pairs, native_edges):
                    if edge is None:
                        continue
                    if (type(edge) is not int or edge <= 0 or edge_ids.setdefault(pair, edge) != edge
                            or edge_pairs.setdefault(edge, pair) != pair):
                        raise ValueError("Blender evaluated edge ID or vertex ownership disagrees")
    if host == "max":
        edge_ids = {pair: index for index, pair in enumerate(sorted(edges), 1)}
    return triangles, vertices, edges, edge_ids


def read_max_triangles(scene, obj, transform):
    return read_evaluated_triangles(scene, obj, transform, "max")


def connected_planar_group(triangles, faces, edge_faces, label):
    points, _ = triangles[faces[0]]
    normal = unit(cross(sub(points[1], points[0]), sub(points[2], points[0])))
    pending, visited = [faces[0]], set()
    group = set(faces)
    while pending:
        face = pending.pop()
        if face in visited:
            continue
        visited.add(face)
        tri, raw = triangles[face]
        if any(abs(dot(sub(point, points[0]), normal)) > MESH_EPS_MM for point in tri):
            raise ValueError(f"{label} seam logical face contains non-coplanar triangles")
        for pair in combinations(raw["vertex_ids"], 2):
            pending.extend((edge_faces[tuple(sorted(pair))] & group) - visited)
    if visited != group:
        raise ValueError(f"{label} seam logical face native triangles are disconnected")


def evaluated_member_faces(native, snapshot, host):
    label = "Max" if host == "max" else "Blender"
    minimum_id = 0 if host == "blender" else 1
    triangles, vertices, edge_faces, edge_ids = snapshot
    raw_groups = native.get("face_triangles")
    if not isinstance(raw_groups, dict):
        raise ValueError(f"{label} seam lacks logical face to native triangle mapping")
    native_polygons = defaultdict(set)
    if host == "blender":
        for raw_id, (_, raw) in triangles.items():
            native_polygons[raw["face"]].add(raw_id)
    groups, owners = {}, {}
    for key, faces in raw_groups.items():
        fid = int(key)
        if fid < minimum_id or str(fid) != key or not isinstance(faces, list) or not faces:
            raise ValueError(f"{label} seam logical face mapping is invalid")
        for face in faces:
            if type(face) is not int or face not in triangles or face in owners:
                raise ValueError(f"{label} seam triangle mapping missing or duplicated")
            owners[face] = fid
        if host == "blender" and native_polygons[fid] != set(faces):
            raise ValueError("Blender seam logical face disagrees with native polygon triangle ownership")
        connected_planar_group(triangles, faces, edge_faces, label)
        groups[fid] = faces
    expected = set()
    for edges in native["edges"].values():
        for edge in edges:
            adjacent = edge["face_pids"]
            expected.update(adjacent)
            ids = edge.get("vertex_ids")
            if (not isinstance(ids, list) or len(ids) != 2 or any(type(idx) is not int or idx not in vertices for idx in ids)
                    or ids[0] == ids[1]):
                raise ValueError(f"{label} solid seam edge lacks evaluated vertices")
            pair = tuple(sorted(ids))
            actual = edge_faces.get(pair, set())
            if len(actual) != 2 or {owners.get(face) for face in actual} != set(adjacent):
                raise ValueError(f"{label} solid seam edge snapshot adjacent faces disagree")
            if edge["pid"] != edge_ids.get(pair):
                raise ValueError(f"{label} solid seam edge snapshot ID disagrees")
            if host == "blender":
                for face in actual:
                    raw = triangles[face][1]
                    if edge["pid"] not in raw["edge_ids"]:
                        raise ValueError("Blender seam edge is a triangulation diagonal or lacks native edge")
            if len(edge["points_mm"]) != 2 or any(
                    norm(sub(vertices[idx], vector(point, 3, f"{label} solid seam edge endpoint"))) > MESH_EPS_MM
                    for idx, point in zip(ids, edge["points_mm"])):
                raise ValueError(f"{label} solid seam edge snapshot endpoints disagree")
    if set(groups) != expected:
        raise ValueError(f"{label} seam logical faces disagree with member scope")
    return {fid: [triangles[face][0] for face in faces] for fid, faces in groups.items()}, (triangles, groups)


def inspect_member(scene, surface, planned, native, instances, transform, cache, host):
    if native is None:
        raise ValueError("Approved seam member lacks native readback for current model")
    path = text(native.get("instance_path"), "seam member full instance_path")
    hosts = instances[stable_key(surface["host_ref"])]
    if len(hosts) != 1:
        raise ValueError("Approved seam member host missing or duplicated")
    host_path = hosts[0]
    under_host = (is_native_descendant(scene, path, host_path) if host in {"max", "blender"}
                  else path == host_path or path.startswith(host_path + "/"))
    if not under_host:
        raise ValueError("Seam member native instance path disagrees with approved host")
    obj = scene.objects[path]
    if not obj["visible"] or obj["mesh"] is None:
        raise ValueError("Seam member is not in native visible geometry")
    plane = surface_plane(surface)
    boundary = surface["boundary_st_mm"]
    if not isinstance(boundary, list) or len(boundary) < 3 or not all(vec(point, 2) for point in boundary):
        raise ValueError("Invalid surface setout boundary")
    if not isinstance(planned["points_st_mm"], list) or len(planned["points_st_mm"]) != 2:
        raise ValueError("Host criterion requires straight groove with two approved endpoints")
    guide = [vector(point, 2, "approved seam line") for point in planned["points_st_mm"]]
    if (any(not (inside(point, boundary) or
                min(segment_distance(point, *edge) for edge in polygon_segments(boundary)) <= MESH_EPS_MM)
            for point in (*guide, lerp(*guide, 0.5))) or
            any(segments_cross(*guide, *edge) for edge in polygon_segments(boundary))):
        raise ValueError("Approved seam line exceeds finish surface boundary")
    for hole in surface.get("holes_st_mm", []):
        if not isinstance(hole, list) or len(hole) < 3 or not all(vec(point, 2) for point in hole):
            raise ValueError("Invalid approved finish surface hole contour")
        if (any(inside(point, hole) for point in (*guide, lerp(*guide, 0.5))) or
                any(segments_cross(*guide, *edge) for edge in polygon_segments(hole))):
            raise ValueError("Approved seam line crosses finish surface hole")
    start, end = (on_plane(plane, point) for point in guide)
    direction = unit(sub(end, start))
    evaluated_faces = None
    if host in {"max", "blender"}:
        if path not in cache:
            cache[path] = read_evaluated_triangles(scene, obj, transform, host)
        triangles, evaluated_faces = evaluated_member_faces(native, cache[path], host)
    else:
        if path not in cache:
            cache[path] = defaultdict(list)
            for face, tri in mesh_triangles(scene, obj):
                cache[path][face].append(tuple(xyz(transform, list(point)) for point in tri))
        triangles = cache[path]
    edges, finish_faces = check_edges(native, triangles, start, direction, minimum_face_id=0 if host == "blender" else 1)
    return obj, plane, start, end, triangles, edges, finish_faces, evaluated_faces


def inspect_seam(rows, scene, scope, seam_key, seam, instances, cache):
    zones, surfaces, _, planned_members, keepouts, observed, evidence, transform, source = scope
    prefix = "/".join(seam_key)
    approved_members = planned_members[seam_key]
    try:
        approval(seam, evidence, {"zone_ref", "members", "pairs", "tolerances"})
        zone = zones[stable_key(seam["zone_ref"])]
        allowed = {stable_key(ref) for ref in zone["surface_refs"]}
        scope_by_member = {mid: stable_key(member["surface_ref"]) for mid, member in approved_members.items()}
        if len(approved_members) != 3 or not set(scope_by_member.values()) <= allowed:
            raise ValueError("A seam set must reference wall, floor, and ceiling surfaces in the same zone")
        roles = {mid: surfaces[ref]["role"] for mid, ref in scope_by_member.items()}
        pairs = keys(seam["pairs"])
        if (set(roles.values()) != {"wall", "floor", "ceiling"} or len(pairs) != 2 or
                {frozenset(roles[pair[role + "_member_id"]] for role in ("a", "b")) for pair in pairs.values()}
                != {frozenset(("wall", "floor")), frozenset(("wall", "ceiling"))}):
            raise ValueError("Approved seam pairs must cover both wall-floor and wall-ceiling folds")
        by_role = {role: scope_by_member[mid] for mid, role in roles.items()}
        wall = surfaces[by_role["wall"]]
        if (wall.get("finished_side") not in ("left", "right") or
                any(stable_key(wall[f"{role}_ref"]) != by_role[role] for role in ("floor", "ceiling"))):
            raise ValueError("Wall finished_side or floor/ceiling references disagree with seam pairs")
        limits = tolerances(seam["tolerances"])
    except CHECK_ERRORS as exc:
        for kind in ("geometry", "uv"):
            record(rows, prefix + "/" + kind, kind, [], source, error=str(exc))
        return

    native_members = {}
    for mid, planned in approved_members.items():
        surface_ref = scope_by_member[mid]
        surface = surfaces[surface_ref]
        native = observed.get((*seam_key, mid))
        path = native.get("instance_path") if native else None
        objects = [path] if isinstance(path, str) and path in scene.objects else []
        key = prefix + "/" + mid
        mode = planned.get("uv", {}).get("mode", "geometry_only")
        try:
            approval(surface, evidence, {"role", "host_ref", "plane", "boundary_st_mm", "holes_st_mm",
                                         "setout", "finished_side", "ffl_z_mm", "ceiling_finish_z_mm",
                                         "floor_ref", "ceiling_ref"})
            proof = inspect_member(scene, surface, planned, native, instances, transform, cache, source.get("host"))
            obj, plane, start, end, triangles, edges, finish_faces, evaluated_faces = proof
            center, metric, failed = geometry_metrics(edges, plane, start, end, planned["joint_profile"], limits, surface)
            native_members[mid] = {"center": center, "approved": (start, end), "obj": obj,
                                   "mode": mode, "chart": None}
            position = lerp(*center, 0.5)
            record(rows, key + "/geometry", "geometry", objects, source, point=position,
                   metric=metric, failed=failed)
        except CHECK_ERRORS as exc:
            record(rows, key + "/geometry", "geometry", objects, source, error=str(exc))
            if mode != "geometry_only":
                record(rows, key + "/uv", "uv", objects, source, error=str(exc))
            continue

        try:
            design = planned.get("uv", {"mode": "geometry_only"})
            metric, failed, chart = evaluate_uv(scene, obj, native, design, seam["tolerances"],
                                                edges, finish_faces, triangles, plane, evaluated_faces, source.get("host"))
            native_members[mid]["chart"] = chart
            if mode != "geometry_only":
                record(rows, key + "/uv", "uv", objects, source, point=position,
                       metric=metric, failed=failed)
        except CHECK_ERRORS as exc:
            record(rows, key + "/uv", "uv", objects, source, point=position, error=str(exc))

        for keepout in keepouts:
            if stable_key(keepout["surface_ref"]) != surface_ref:
                continue
            keep_key = key + "/keepout/" + "/".join(stable_key(keepout))
            try:
                approval(keepout, evidence, {"surface_ref", "object_ref", "point_st_mm",
                                             "footprint_st_mm", "min_clearance_mm"})
                distance = keepout_clearance(keepout, plane, edges)
                minimum = limit(keepout["min_clearance_mm"], "keepout clearance")
                metric = {"clearance_mm": distance, "min_clearance_mm": minimum,
                          "object_ref": keepout["object_ref"],
                          "point_st_mm": keepout.get("point_st_mm"),
                          "footprint_st_mm": keepout.get("footprint_st_mm")}
                failed = ["keepout clearance below minimum"] if distance < minimum else []
                record(rows, keep_key, "geometry", objects, source, point=position,
                       metric=metric, failed=failed)
            except CHECK_ERRORS as exc:
                record(rows, keep_key, "geometry", objects, source, point=position, error=str(exc))

    for pair_id, pair in pairs.items():
        key = prefix + "/pair/" + pair_id
        a, b = (native_members.get(pair[role + "_member_id"]) for role in ("a", "b"))
        objects = [member["obj"]["id"] for member in (a, b) if member]
        if a is None or b is None:
            record(rows, key, "geometry", objects, source, error="Fold pair missing one native seam side")
            continue
        try:
            approved = {mid: {"center": item["approved"]} for mid, item in native_members.items()}
            _, invalid, _ = pair_metrics(pair, approved, MESH_EPS_MM)
            if invalid:
                raise ValueError("Approved fold disagrees with station of the two approved seam lines")
            metric, failed, endpoints = pair_metrics(pair, native_members, limits["station_mm"])
            record(rows, key, "geometry", objects, source, point=lerp(*endpoints, 0.5),
                   metric=metric, failed=failed)
        except CHECK_ERRORS as exc:
            record(rows, key, "geometry", objects, source, error=str(exc))
            continue
        if "continuous" in (a["mode"], b["mode"]):
            check_continuous(rows, key, objects, source, endpoints, a, b)


def check_continuous(rows, key, objects, source, endpoints, a, b):
    key += "/uv"
    point = lerp(*endpoints, 0.5)
    first, second = a["chart"], b["chart"]
    if (first is None or second is None or (a["mode"], b["mode"]) != ("continuous", "continuous")
            or (first["texture_sha256"], first["wrap"]) != (second["texture_sha256"], second["wrap"])):
        record(rows, key, "uv", objects, source, point=point,
               error="Continuous texture lacks paired approval mode or comparable effective texture")
        return
    phase = phase_delta(first["at"](endpoints[0]), second["at"](endpoints[1]), first["wrap"])
    threshold = min(first["phase_limit"], second["phase_limit"])
    record(rows, key, "uv", objects, source, point=point,
           metric={"phase_error_cycles": phase, "limit_cycles": threshold},
           failed=["fold UV phase discontinuity"] if phase > threshold + 1e-8 else [])


def evaluate(scene, audit):
    if "finish_seam_evidence" not in scene.data and (audit is None or "finish_seams" not in audit.doc):
        return None
    try:
        scope = read_scope(scene, audit)
        seams = scope[2]
        nodes = scene.data.get("organization", {}).get("nodes", {})
        instances = defaultdict(list)
        for path, obj in scene.objects.items():
            identity = nodes.get(path, obj)
            if identity.get("uid") and identity.get("sub_id"):
                instances[stable_key(identity)].append(path)
        rows, cache = [], {}
        for seam_key, seam in seams.items():
            inspect_seam(rows, scene, scope, seam_key, seam, instances, cache)
        report, blockers = summary(rows, len(seams))
        context = scope[-1].get("context")
        if context is not None:
            report["native_context"] = context
        return report, blockers
    except CHECK_ERRORS as exc:
        reason = str(exc)
        return summary([], 0, reason)[0], [
            {"kind": "coverage", "status": UNKNOWN, "priority": "P0", "reason": reason, "objects": []}
        ]
