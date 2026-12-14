"""Native Blender cold-scene export and an independent same-process active readback."""
import argparse
import hashlib
import json
import array
import math
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import sys
import bpy
from mathutils import Euler, Matrix, Vector
sys.path.insert(0,str(Path(__file__).resolve().parent))
from export_io import Writer, atomic_json, digest
from geometry_checks import xyz
from seam_checks import IDENTITY, ROLES, frame_transform, on_triangle, stable_key, triangle_weights, witness_point

def matrix(m,factor):
    return [m[r][c]*(factor if c==3 and r<3 else 1) for r in range(4) for c in range(4)]

def native_id(obj):
    lib=obj.library.filepath if obj.library else ""
    return (lib+"::" if lib else "")+obj.name_full

def stable_id(inst):
    prefix=native_id(inst.object.original)
    if inst.is_instance:
        p=inst.parent.original
        return native_id(p)+"/"+prefix+"@"+",".join(str(i) for i in inst.persistent_id if i!=2147483647)
    return prefix

def allowed(inst):
    obj=inst.object
    if obj.hide_render or (inst.is_instance and inst.parent and inst.parent.hide_render):return False
    return inst.show_self

def custom(obj):
    out={}
    for k in ("assembly_id","host","rest_on","companions","role","mount","level","tier","evidence"):
        if k not in obj:continue
        v=obj[k];v=v.to_list() if hasattr(v,"to_list") else v
        if isinstance(v,str) and v.startswith("["):
            try:v=json.loads(v)
            except ValueError:pass
        out[k]=v
    return out

def matkey(mat):return (mat.library.filepath+"::" if mat and mat.library else "")+mat.name_full if mat else None

def store_image(data,folder,suffix):
    folder.mkdir(parents=True,exist_ok=True)
    sha=hashlib.sha256(data).hexdigest()
    path=folder/(sha+suffix)
    if not path.exists() or digest(path)!=sha:
        with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
            f.write(data)
            tmp=f.name
        os.replace(tmp,path)
    return dict(path=str(path),sha256=sha,embedded=True)

def describe(mat,folder):
    textures=[];seen=set()
    def visit(tree):
        if not tree or tree.as_pointer() in seen:return
        seen.add(tree.as_pointer())
        for n in tree.nodes:
            image=getattr(n,"image",None)
            if image:
                path=Path(bpy.path.abspath(image.filepath,library=image.library))
                if image.packed_files:
                    for part in image.packed_files:
                        original=part.filepath or image.filepath or image.name_full
                        slot=store_image(part.packed_file.data,folder,Path(original).suffix.lower() or ".image")
                        textures.append(dict(slot,original_path=original,source_kind="PACKED"))
                elif image.source in {"GENERATED","VIEWER"}:
                    count=len(image.pixels);dims=list(image.size)
                    if count and min(dims)>0 and count % (dims[0]*dims[1])==0:
                        samples=array.array('f',[0])*count
                        image.pixels.foreach_get(samples)
                        if not all(map(math.isfinite,samples)):raise ValueError("Nonfinite native pixels: "+image.name_full)
                        if sys.byteorder!="little":samples.byteswap()
                        slot=store_image(samples.tobytes(),folder,".f32")
                        textures.append(dict(slot,original_path=image.name_full,source_kind=image.source,
                            generated=True,dimensions=dims,channels=count//(dims[0]*dims[1]),pixel_encoding="float32le"))
                    else:
                        textures.append(dict(path=image.name_full,sha256=None,embedded=True,generated=True,source_kind=image.source))
                else:
                    unresolved=path.as_posix()
                    paths=list(path.parent.glob(path.name.replace("<UDIM>","[0-9][0-9][0-9][0-9]"))) if "<UDIM>" in path.name else [path]
                    for tile in paths or [path]:
                        textures.append(dict(path=str(tile),embedded=False,sha256=digest(tile) if tile.is_file() else None))
            if n.type=="GROUP":visit(n.node_tree)
    visit(mat.node_tree)
    display=[round(c*255) for c in mat.diffuse_color[:3]]
    color=display
    if mat.node_tree:
        output=next((n for n in mat.node_tree.nodes if n.type=="OUTPUT_MATERIAL" and n.is_active_output),None)
        surface=output.inputs.get("Surface") if output else None
        shader=surface.links[0].from_node if surface and surface.is_linked else None
        socket=shader.inputs.get("Base Color") if shader and shader.type=="BSDF_PRINCIPLED" else None
        color=[round(c*255) for c in socket.default_value[:3]] if socket and not socket.is_linked else None
    return dict(id=matkey(mat),name=mat.name,color=color,display_color=display,textures=textures,
                backface_culling=bool(mat.use_backface_culling))

def organization_view_layer(view_layer, source_objects):
    direct_render = set()
    uncertain_render = set()

    def visit(layer_collection, restricted):
        collection = layer_collection.collection
        if layer_collection.exclude or collection.hide_render:
            return
        restricted = restricted or layer_collection.holdout or layer_collection.indirect_only
        eligible = uncertain_render if restricted else direct_render
        eligible.update(native_id(obj) for obj in collection.objects)
        for child in layer_collection.children:
            visit(child, restricted)

    if view_layer.use:
        visit(view_layer.layer_collection, False)
    visible_objects = {native_id(obj) for obj in view_layer.objects}
    viewport = {}
    render = {}
    for uid, obj in source_objects.items():
        # A visibility result is about this source placement in this layer. An
        # instance may also show the same geometry at a different placement.
        viewport[uid] = uid in visible_objects and bool(obj.visible_get(view_layer=view_layer))
        if obj.hide_render:
            render[uid] = False
        elif uid in uncertain_render:
            render[uid] = None
        elif uid in direct_render:
            render[uid] = True
        else:
            render[uid] = False
    return {"viewport": viewport, "render": render}

def native_organization(scene):
    source_objects = {}
    memberships = {}
    pending = [scene.collection]
    visited = set()
    while pending:
        collection = pending.pop()
        uid = native_id(collection)
        if uid in visited:
            continue
        visited.add(uid)
        pending.extend(collection.children)
        for obj in collection.objects:
            object_id = native_id(obj)
            source_objects[object_id] = obj
            memberships.setdefault(object_id, set()).add(uid)

    nodes = {}
    for uid, obj in source_objects.items():
        definition = native_id(obj.data) if obj.type == "MESH" and obj.data else None
        instance = obj.instance_collection if obj.instance_type == "COLLECTION" else None
        row = {
            "name": obj.name,
            "kind": obj.type,
            "parent": native_id(obj.parent) if obj.parent else None,
            "collections": sorted(memberships[uid]),
            "data": definition,
            "instance_collection": native_id(instance) if instance else None,
        }
        business_id = obj.get("business_id") or obj.get("space_model_uid")
        if isinstance(business_id, str) and business_id:
            row["business_id"] = business_id
        for field in ("uid", "sub_id"):
            value = obj.get("space_model_" + field)
            if isinstance(value, str) and value.strip():
                row[field] = value
        nodes[uid] = row
    return {
        "schema": "dcc-organization-native/1",
        "host": "blender",
        "nodes": nodes,
        "contexts": {view_layer.name: organization_view_layer(view_layer, source_objects)
                     for view_layer in scene.view_layers},
    }

GEOMETRY_TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
SHADER_TARGETS = {"CYCLES": "CYCLES", "BLENDER_EEVEE": "EEVEE"}


def evaluation_context(scene, view_layer, graph, render_equivalent=False):
    return dict(scene=scene.name, view_layer=view_layer.name, frame=scene.frame_current,
                subframe=scene.frame_subframe, engine=scene.render.engine, depsgraph_mode=graph.mode,
                render_equivalent=render_equivalent)


def equivalent_geometry(scene, obj, inst):
    if (inst.is_instance or obj.type != "MESH" or obj.mode != "OBJECT" or scene.render.use_simplify
            or obj.data.shape_keys is not None or obj.animation_data or obj.constraints):
        return False
    if any(mod.show_viewport != mod.show_render or (mod.show_render and mod.type != "WELD")
           for mod in obj.modifiers):
        return False
    parent = obj.parent
    while parent is not None:
        if parent.animation_data or parent.constraints:
            return False
        parent = parent.parent
    return True


def input_link(node, socket):
    port = node.inputs.get(socket)
    if port is None:
        return None
    links = [link for link in port.links if link.is_valid and not link.is_muted and not link.from_node.mute]
    return links[0] if len(links) == 1 else None


def active_output(tree, engine):
    target = SHADER_TARGETS.get(engine)
    if target is None or tree is None:
        return None
    return tree.get_output_node(target) or tree.get_output_node("ALL")


def image_hash(image):
    if image.source != "FILE":
        return None
    if image.packed_files:
        if len(image.packed_files) != 1:
            return None
        return hashlib.sha256(image.packed_files[0].packed_file.data).hexdigest()
    path = Path(bpy.path.abspath(image.filepath, library=image.library))
    return digest(path) if path.is_file() else None


def finish_binding(material, engine):
    if material is None or not material.use_nodes or material.animation_data:
        return None
    tree = material.node_tree
    if tree is None or tree.animation_data:
        return None
    output = active_output(tree, engine)
    surface_link = input_link(output, "Surface") if output is not None and not output.mute else None
    shader = surface_link.from_node if surface_link else None
    if shader is None or shader.type != "BSDF_PRINCIPLED" or surface_link.from_socket.identifier != "BSDF":
        return None
    color_link = input_link(shader, "Base Color")
    image_node = color_link.from_node if color_link else None
    if (image_node is None or image_node.type != "TEX_IMAGE" or image_node.image is None
            or color_link.from_socket.identifier != "Color" or image_node.projection != "FLAT"
            or image_node.extension != "REPEAT"):
        return None
    # Material displacement can alter where a nominal mesh surface appears at render time.
    if output.inputs["Displacement"].is_linked:
        return None
    path = [output.name, shader.name, image_node.name]
    coordinates = image_node.inputs["Vector"]
    uv_link = input_link(image_node, "Vector")
    if coordinates.is_linked and uv_link is None:
        return None
    scale = (1.0, 1.0, 1.0)
    angles = offset = (0.0, 0.0, 0.0)
    rotation = Matrix.Identity(3)
    if uv_link is not None and uv_link.from_node.type == "MAPPING":
        mapping = uv_link.from_node
        names = ("Scale", "Rotation", "Location")
        if (mapping.vector_type != "POINT" or uv_link.from_socket.identifier != "Vector"
                or any(mapping.inputs[name].is_linked for name in names)):
            return None
        scale, angles, offset = (tuple(mapping.inputs[name].default_value) for name in names)
        if not all(math.isfinite(value) for items in (scale, angles, offset) for value in items):
            return None
        rotation = Euler(angles, "XYZ").to_matrix()
        uv_link = input_link(mapping, "Vector")
        if uv_link is None:
            return None
        path.append(mapping.name)
    uv_layer = None
    if uv_link is not None:
        node, socket = uv_link.from_node, uv_link.from_socket.identifier
        if getattr(node, "from_instancer", False) or socket != "UV" or node.type not in {"UVMAP", "TEX_COORD"}:
            return None
        if node.type == "UVMAP":
            uv_layer = node.uv_map or None
        path.append(node.name)
    else:
        path.append("Image Texture default render UV")
    texture = image_hash(image_node.image)
    if texture is None:
        return None
    return dict(uv_layer=uv_layer, texture_sha256=texture, node_path=path, rotation=rotation,
                point_mapping=dict(location=offset, rotation=angles, scale=scale))


def triangle_mapping(mesh, loops, binding):
    if binding is None:
        return None
    name = binding["uv_layer"]
    layer = mesh.uv_layers.get(name) if name else next((item for item in mesh.uv_layers if item.active_render), None)
    if layer is None:
        return None
    base, values = [], []
    point_mapping = binding["point_mapping"]
    for loop in loops:
        u, v = layer.uv[loop].vector
        source = (u * point_mapping["scale"][0], v * point_mapping["scale"][1], 0.0)
        result = [sum(binding["rotation"][axis][column] * source[column] for column in range(3))
                  + point_mapping["location"][axis] for axis in range(2)]
        if not all(math.isfinite(value) for value in (u, v, *result)):
            return None
        base.append([u, v])
        values.append(result)
    return dict(uv_layer=layer.name, texture_sha256=binding["texture_sha256"],
                node_path=binding["node_path"], source_uv=base, point_mapping=point_mapping, uv=values)


def polygon_edges(mesh):
    """Only polygon boundary edges qualify; loop tessellation adds internal diagonals."""
    uses = defaultdict(set)
    boundaries = {}
    for poly in mesh.polygons:
        boundaries[poly.index] = {}
        for loop_index in poly.loop_indices:
            edge = mesh.edges[mesh.loops[loop_index].edge_index]
            pair = tuple(sorted(index + 1 for index in edge.vertices))
            boundaries[poly.index][pair] = edge.index + 1
            uses[edge.index + 1].add(poly.index)
    return boundaries, uses


def vertex_pair(ids):
    if (not isinstance(ids, list) or len(ids) != 2 or ids[0] == ids[1]
            or any(type(index) is not int or index <= 0 for index in ids)):
        raise ValueError("Invalid Blender evaluated edge vertex pair")
    return tuple(sorted(ids))


class FinishSeams:
    def __init__(self, options):
        layout = options["layout"]
        self.path = Path(layout["path"]).resolve(strict=True)
        self.sha = digest(self.path)
        if options.get("required") is not True or self.sha != layout["sha256"]:
            raise ValueError("Blender finish layout is missing or differs from its approved hash")
        document = json.loads(self.path.read_text(encoding="utf-8-sig"))["finish_layout"]
        self.frame_id = document["frame_id"]
        self.transform = frame_transform(document.get("native_to_project", IDENTITY))
        surfaces = {stable_key(item): item for item in document["surfaces"]}
        zones = {stable_key(item) for item in options.get("zone_refs", document["zones"])}
        self.targets = {}
        for seam in document["seam_sets"]:
            if stable_key(seam["zone_ref"]) in zones:
                for member in seam["members"]:
                    name = "/".join((*stable_key(seam), member["id"]))
                    self.targets[name] = (seam, member, surfaces[stable_key(member["surface_ref"])])
        self.rows = []
        self.panels = defaultdict(list)
        self.errors = []
        self.render_equivalent = True
        self.observed_objects = set()
        self.bindings = {}

    def locators(self, obj, field):
        raw = obj.get(field)
        if not raw:
            return {}
        if not isinstance(raw, str):
            raise ValueError(f"{native_id(obj)} {field} must be a JSON object string")
        items = json.loads(raw)
        if not isinstance(items, dict):
            raise ValueError(f"{native_id(obj)} {field} must be a JSON object")
        return {name: roles for name, roles in items.items() if name in self.targets}

    def binding(self, mat, engine):
        key = matkey(mat)
        if key not in self.bindings:
            self.bindings[key] = finish_binding(mat, engine)
        return self.bindings[key]

    def capture(self, row, mesh, factor, triangles, edge_uses, locators, panel_locators, owner):
        ident = row["id"]
        self.observed_objects.add(ident)
        vertices = {vert.index + 1: xyz(self.transform, list(xyz(row["world"], [v * factor for v in vert.co])))
                    for vert in mesh.vertices}
        index_by_pair = {tuple(sorted(index + 1 for index in edge.vertices)): edge.index + 1
                         for edge in mesh.edges}
        polygon_tris = defaultdict(list)
        for triangle_id, raw in triangles.items():
            polygon_tris[raw["face"]].append(triangle_id)

        def edge(pair, adjacent_count):
            ids = vertex_pair(pair)
            index = index_by_pair[ids]
            adjacent = sorted(edge_uses[index])
            if len(adjacent) not in adjacent_count:
                raise ValueError("Blender evaluated edge adjacency does not match the approved lip or groove")
            return dict(pid=index, vertex_ids=list(ids), points_mm=[vertices[index] for index in ids],
                        face_pids=adjacent)

        for name, roles in panel_locators.items():
            try:
                if not isinstance(roles, dict) or len(roles) != 1 or set(owner) != {"uid", "sub_id"}:
                    raise ValueError("Blender panel requires a stable owner and one native lip")
                role, pair = next(iter(roles.items()))
                if role not in {"lip_a", "lip_b"}:
                    raise ValueError("Unknown Blender panel lip role")
                self.panels[name].append(dict(edge(pair, (1, 2)), role=role, instance_path=ident, owner_ref=owner))
            except (KeyError, ValueError, TypeError) as error:
                self.errors.append(dict(instance_path=ident, member=name, reason=str(error)))
        for name, roles in locators.items():
            try:
                if not isinstance(roles, dict) or set(roles) != set(ROLES):
                    raise ValueError("Four native Blender groove edge locators are required")
                edges = {role: [edge(pair, (2,))] for role, pair in roles.items()}
                faces = sorted({face for items in edges.values() for face in items[0]["face_pids"]})
                seam, member, surface = self.targets[name]
                witnesses = self.witnesses(member, surface, edges, vertices, triangles, polygon_tris)
                self.rows.append(dict(seam_ref={field: seam[field] for field in ("uid", "sub_id")},
                                      member_id=member["id"], instance_path=ident, edges=edges,
                                      face_triangles={str(face): polygon_tris[face] for face in faces},
                                      witnesses=witnesses))
            except (KeyError, ValueError, TypeError) as error:
                self.errors.append(dict(instance_path=ident, member=name, reason=str(error)))

    @staticmethod
    def witnesses(member, surface, edges, vertices, triangles, polygon_tris):
        design = member.get("uv", {"mode": "geometry_only"})
        if design["mode"] == "geometry_only":
            return []
        start, end = member["points_st_mm"]
        plane = surface["plane"]
        direction = [(end[0] - start[0]) * s + (end[1] - start[1]) * t
                     for s, t in zip(plane["axis_s"], plane["axis_t"])]
        ordered = {role: sorted(items[0]["points_mm"], key=lambda point: sum(p*d for p, d in zip(point, direction)))
                   for role, items in edges.items()}
        rows = []
        for spec in design["witnesses"]:
            lip = spec["lip"]
            finish = set(edges[lip][0]["face_pids"]) - set(edges["bottom_" + lip[-1]][0]["face_pids"])
            if len(finish) != 1 or spec["side"] != "front":
                continue
            face, = finish
            point = witness_point(ordered, spec)
            candidates = []
            unknown = False
            for triangle_id in polygon_tris[face]:
                triangle = triangles[triangle_id]
                positions = [vertices[index] for index in triangle["vertex_ids"]]
                if not on_triangle(point, positions):
                    continue
                mapping = triangle.get("finish_mapping")
                if mapping is None or not triangle["front"]:
                    unknown = True
                    break
                weights = triangle_weights(point, positions)
                uv = [sum(weight * coord[axis] for weight, coord in zip(weights, mapping["uv"]))
                      for axis in range(2)]
                candidates.append(dict(id=spec["id"], face_pid=face, triangle_pid=triangle_id, side="front",
                                       material_id=triangle["front"], texture_sha256=mapping["texture_sha256"],
                                       uv_layer=mapping["uv_layer"], node_path=mapping["node_path"],
                                       point_mm=point, uvq=uv + [1], mapping="explicit"))
            if not unknown and candidates and all(
                    all(hit[field] == candidates[0][field] for field in ("material_id","texture_sha256","uv_layer","node_path"))
                    and max(abs(a-b) for a, b in zip(hit["uvq"], candidates[0]["uvq"])) <= 1e-6 for hit in candidates):
                rows.append(candidates[0])
        return rows

    def write(self, writer, version, context):
        if digest(self.path) != self.sha:
            raise ValueError("Approved Blender finish layout changed during export")
        emitted = set()
        for row in self.rows:
            name = "/".join((*stable_key(row["seam_ref"]), row["member_id"]))
            if self.panels[name]:
                row["panel_edges"] = sorted(self.panels[name], key=lambda panel: (panel["role"], panel["instance_path"]))
            emitted.add(name)
        for name, panels in self.panels.items():
            if name in emitted or not panels:
                continue
            seam, member, surface = self.targets[name]
            host = stable_key(surface["host_ref"])
            nodes = writer.scene["organization"]["nodes"]
            hosts = [pid for pid, node in nodes.items() if (node.get("uid"), node.get("sub_id")) == host]
            if len(hosts) == 1:
                self.rows.append(dict(seam_ref={field: seam[field] for field in ("uid", "sub_id")},
                                      member_id=member["id"], instance_path=hosts[0], edges={}, witnesses=[],
                                      panel_edges=sorted(panels, key=lambda panel: (panel["role"], panel["instance_path"]))))
            else:
                self.errors.append(dict(member=name, reason="Blender panel evidence needs one native finish host"))
        path = writer.path.with_name("finish-seams-native.json")
        atomic_json(path, dict(schema="dcc-finish-seams-native/1", host="blender", version=version,
                               context=context, model_sha256=writer.start, layout_sha256=self.sha,
                               frame_id=self.frame_id, native_to_project=self.transform, rows=self.rows,
                               errors=self.errors))
        writer.scene["finish_seam_context"] = context
        writer.scene["finish_seam_evidence"] = dict(path=path.name, sha256=digest(path))


def _active_snapshot():
    context = bpy.context
    if context.window is None:
        raise ValueError("Active Blender readback requires a confirmed window context")
    graph = context.evaluated_depsgraph_get()
    layer = context.view_layer
    active = layer.objects.active
    return graph, dict(
        schema="dcc-blender-active-readback/1", pid=os.getpid(), host_version=bpy.app.version_string,
        filepath=bpy.data.filepath or None, is_dirty=bool(bpy.data.is_dirty),
        context=evaluation_context(context.scene, layer, graph),
        selected=sorted(native_id(obj) for obj in layer.objects if obj.select_get(view_layer=layer)),
        active=native_id(active) if active is not None else None,
    )


def active_readback(expected_pid, targets=()):
    """Read the requested already-open Blender process without changing or saving its state."""
    if bpy.app.background or type(expected_pid) is not int or expected_pid != os.getpid():
        raise ValueError("Blender active readback requires the targeted existing foreground PID")
    graph, report = _active_snapshot()
    requested = list(targets) or report["selected"]
    if any(not isinstance(uid, str) or not uid for uid in requested) or len(set(requested)) != len(requested):
        raise ValueError("Active Blender targets must be unique exact native IDs")
    factor = 1000 * bpy.context.scene.unit_settings.scale_length
    objects = {native_id(obj): obj for obj in bpy.context.view_layer.objects}
    if set(requested) - objects.keys():
        raise ValueError("Blender active targets are absent from the current view layer")
    rows = []
    for uid in requested:
        source = objects[uid]
        if source.mode != "OBJECT":
            raise ValueError("Active Blender object is in edit mode and its paired evaluation is unverified")
        obj = source.evaluated_get(graph)
        row = dict(id=uid, type=obj.type, bounds_mm=None, evaluated_polygons=None,
                   materials=[], uv_layers=[], modifier_types=[mod.type for mod in obj.modifiers])
        if obj.type in GEOMETRY_TYPES:
            mesh = obj.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
            if mesh is None:
                raise ValueError(f"No evaluated mesh for active Blender object {uid}")
            try:
                coords = [obj.matrix_world @ vert.co for vert in mesh.vertices]
                if coords:
                    row["bounds_mm"] = [[fn(p[axis] * factor for p in coords) for axis in range(3)] for fn in (min, max)]
                row["evaluated_polygons"] = len(mesh.polygons)
                row["uv_layers"] = [layer.name for layer in mesh.uv_layers]
                for slot, item in enumerate(obj.material_slots):
                    material = item.material
                    if material is None:
                        continue
                    binding = finish_binding(material, report["context"]["engine"])
                    row["materials"].append(dict(slot=slot, id=matkey(material),
                                                  effective_mapping={key: binding[key] for key in (
                                                      "uv_layer", "texture_sha256", "node_path")} if binding else None))
            finally:
                obj.to_mesh_clear()
        rows.append(row)
    _, after = _active_snapshot()
    if after != report:
        raise ValueError("Active Blender identity or evaluation context changed during readback")
    return dict(report, observed_at=datetime.now(timezone.utc).isoformat(), objects=rows)


def light_emission(light, engine):
    """Read Cycles power through a direct, constant native Light Output shader."""
    if engine != "CYCLES" or getattr(light.cycles, "is_portal", False):
        return None
    energy, color = light.energy, list(light.color)
    if not math.isfinite(energy) or not all(math.isfinite(value) and value >= 0 for value in color):
        return None
    tree = light.node_tree
    if tree is None:
        return dict(emissive=energy > 0 and any(color), energy=energy, light_color=color, node_path=[])
    if tree.animation_data:
        return None
    output = active_output(tree, engine)
    if output is None or output.type != "OUTPUT_LIGHT" or output.mute:
        return None
    connection = input_link(output, "Surface")
    if connection is None or connection.from_socket.identifier != "Emission":
        return None
    emitter = connection.from_node
    if emitter.type != "EMISSION":
        return None
    strength, shader_color = emitter.inputs.get("Strength"), emitter.inputs.get("Color")
    if (strength is None or shader_color is None or strength.is_linked or shader_color.is_linked):
        return None
    intensity, rgb = strength.default_value, list(shader_color.default_value[:3])
    if not math.isfinite(intensity) or not all(math.isfinite(value) and value >= 0 for value in rgb):
        return None
    # Emission's hidden Weight socket is a GPU compiler input, independent of native light power.
    return dict(emissive=energy > 0 and intensity > 0 and any(a > 0 and b > 0 for a, b in zip(color, rgb)),
                energy=energy, light_color=color, shader_strength=intensity, shader_color=rgb,
                node_path=[output.name, emitter.name])


def native_light(obj, row, transform, factor, render_visibility, engine):
    light = obj.data
    result = dict(id=row["id"], type=light.type, enabled=row["visible"], intensity=light.energy,
                  unit="W/m²" if light.type == "SUN" else "W", color=list(light.color),
                  world=row["world"])
    host = row.get("host")
    if not host and row.get("role") != "shelf_light_strip":
        return result
    emission = light_emission(light, engine)
    result.update(host=host, enabled=render_visibility, emissive=emission["emissive"] if emission else None,
                  world_endpoints_mm=None, direction_world=None)
    if emission is not None:
        result["emission_evidence"] = emission
    if light.type != "AREA" or light.shape != "RECTANGLE":
        return result
    sizes = (light.size, light.size_y)
    if not all(math.isfinite(value) and value > 0 for value in sizes):
        return result
    axis = 0 if sizes[0] >= sizes[1] else 1
    ends = []
    for sign in (-1, 1):
        point = [0, 0, 0]
        point[axis] = sign * sizes[axis] / 2
        ends.append([value * factor for value in transform @ Vector(point)])
    normal = transform.to_3x3()
    if abs(normal.determinant()) > 1e-12:
        direction = normal.inverted().transposed() @ Vector((0, 0, -1))
        result.update(world_endpoints_mm=ends, direction_world=list(direction.normalized()))
    return result


def aperture_sidecar(writer, objects, render_visibility):
    exported = {row["id"]: row for row in writer.scene["objects"]}
    triangle_cache = {}

    def geometry(ident):
        row = exported[ident]
        if render_visibility.get(ident) is not True or not row.get("mesh"):
            raise ValueError(f"No proven Blender render geometry for aperture object {ident}")
        return row

    def witness(spec):
        ident, face, triangle_id = spec["object"], spec["face"], spec["triangle_pid"]
        owner = geometry(ident)
        if type(face) is not int or face <= 0 or type(triangle_id) is not int or triangle_id < 0:
            raise ValueError("Invalid Blender aperture polygon or loop-triangle selector")
        token = owner["mesh"]
        if token not in triangle_cache:
            reference = writer.scene["meshes"][token]
            source = writer.path.parent / reference["path"]
            if digest(source) != reference["sha256"]:
                raise ValueError("Blender aperture mesh changed during export")
            with source.open(encoding="utf-8") as stream:
                triangles = (json.loads(line) for line in stream)
                triangle_cache[token] = {item["triangle_pid"]: item for item in triangles}
        triangle = triangle_cache[token][triangle_id]
        if triangle["face"] != face:
            raise ValueError("Blender aperture triangle is outside its declared evaluated polygon")
        weights = spec.get("barycentric", [1 / 3] * 3)
        if (not isinstance(weights, list) or len(weights) != 3
                or any(type(value) not in (int, float) or not 0 <= value <= 1 for value in weights)
                or not math.isclose(sum(weights), 1, abs_tol=1e-9, rel_tol=0)):
            raise ValueError("Blender aperture selector does not locate a point inside the native triangle")
        points = [xyz(owner["world"], item) for item in triangle["xyz"]]
        point = [sum(weight * p[axis] for weight, p in zip(weights, points)) for axis in range(3)]
        return dict(object=ident, face=face, point_mm=point)

    def sweep(spec):
        mode = spec["mode"]
        if mode == "none":
            return {"mode": mode}
        if mode != "slide" or spec.get("axis") not in ("x", "y"):
            raise ValueError("Blender native aperture supports fixed or world-axis slide geometry")
        lower, upper = spec["interval"]
        if (not all(type(end) in (int, float) and math.isfinite(end) for end in (lower, upper))
                or lower >= upper):
            raise ValueError("Blender aperture travel must have two ordered finite ends")
        axis = "xy".index(spec["axis"])
        minimum, maximum = [point.copy() for point in geometry(spec["leaf"])["bounds_mm"]]
        minimum[axis] += lower
        maximum[axis] += upper
        separations = []
        for obstacle in spec["obstacles"]:
            other_min, other_max = geometry(obstacle)["bounds_mm"]
            separation = [max(a - d, c - b) for a, b, c, d in zip(minimum, maximum, other_min, other_max)]
            distance = math.sqrt(sum(max(0, delta) ** 2 for delta in separation))
            separations.append(distance if distance > 0 else max(separation))
        return dict(mode=mode, interval=spec["interval"], complete=True, min_clearance_mm=min(separations),
                    obstacles=spec["obstacles"], method="Continuous slide of evaluated world envelopes")

    rows = []
    for obj in objects:
        ident = native_id(obj)
        raw = obj.get("dcc_aperture_spec")
        if not raw or render_visibility.get(ident) is not True:
            continue
        if exported[ident].get("role") not in {"door", "window"}:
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
        except (KeyError, ValueError, TypeError, IndexError) as error:
            rows.append(dict(id=ident, error=str(error)))
    path = writer.path.with_name("apertures-native.json")
    atomic_json(path, dict(model_sha256=writer.start, targets=[row["id"] for row in rows], rows=rows))
    writer.scene["aperture_evidence"] = dict(path=path.name, sha256=digest(path))


def source_triangles(mesh, slots, factor, wants_triangle_ids, boundaries, seams, locators, engine):
    mesh.calc_loop_triangles()
    legacy_uv = mesh.uv_layers.active
    for triangle in mesh.loop_triangles:
        material = slots[triangle.material_index] if triangle.material_index < len(slots) else None
        mat_id = matkey(material)
        culling = bool(material and material.use_backface_culling)
        raw = dict(face=triangle.polygon_index,
                   xyz=[[v * factor for v in mesh.vertices[index].co] for index in triangle.vertices],
                   front=mat_id, back=None if culling else mat_id, back_visible=not culling)
        if legacy_uv:
            raw["uv"] = [list(legacy_uv.uv[index].vector) for index in triangle.loops]
        if wants_triangle_ids or boundaries is not None:
            raw["triangle_pid"] = triangle.index
        if boundaries is not None:
            ids = [index + 1 for index in triangle.vertices]
            face_edges = boundaries[triangle.polygon_index]
            edges = [face_edges.get(tuple(sorted(pair))) for pair in zip(ids, ids[1:] + ids[:1])]
            raw.update(vertex_ids=ids, edge_ids=edges, loop_ids=list(triangle.loops))
            if locators:
                mapping = triangle_mapping(mesh, triangle.loops, seams.binding(material, engine))
                if mapping is not None:
                    raw["finish_mapping"] = mapping
        yield raw


def run(output, finish_seams=None, coupling_apertures=False):
    if not bpy.data.filepath or bpy.data.is_dirty:
        raise ValueError("Save and reopen the Blender model before cold export")
    if (finish_seams is not None or coupling_apertures) and not bpy.app.background:
        raise ValueError("Formal Blender seam or aperture export requires a cold background model")
    context = bpy.context
    scene, view_layer = context.scene, context.view_layer
    factor = 1000 * scene.unit_settings.scale_length
    graph = context.evaluated_depsgraph_get()
    initial_context = evaluation_context(scene, view_layer, graph)
    writer = Writer(output, bpy.data.filepath, "Blender")
    result = writer.scene
    seams = FinishSeams(finish_seams) if finish_seams is not None else None
    result["organization"] = native_organization(scene)
    render_visibility = result["organization"]["contexts"][view_layer.name]["render"]
    all_ids = {stable_id(inst) for inst in graph.object_instances}
    originals = {native_id(inst.object.original) for inst in graph.object_instances}
    missing = [native_id(obj) for obj in scene.objects if native_id(obj) not in originals]
    for ident in missing:
        result["unsupported"].append(dict(id=ident, reason="scene object absent from evaluated view layer"))
    census = sum(1 for _ in graph.object_instances) + len(missing)
    native_visible = sum(bool(allowed(inst)) for inst in graph.object_instances) + sum(
        not obj.hide_render for obj in scene.objects if native_id(obj) in missing)
    face_count, mats, cached, unique_faces = 0, {}, {}, {}
    for inst in graph.object_instances:
        obj = inst.object
        source = obj.original
        ident = stable_id(inst)
        transform = inst.matrix_world.copy()
        visible = bool(allowed(inst))
        parent = inst.parent.original if inst.is_instance and inst.parent else obj.parent.original if obj.parent else None
        pts = [transform @ Vector(point) for point in obj.bound_box]
        attrs = custom(source)
        row = dict(id=ident, name=obj.name, parent=native_id(parent) if parent and native_id(parent) in all_ids else None,
                   visible=visible, world=matrix(transform, factor), mesh=None, native_type=obj.type, materials=[], **attrs)
        row["bounds_mm"] = [[select(p[axis] * factor for p in pts) for axis in range(3)] for select in (min, max)]
        if obj.type in GEOMETRY_TYPES:
            locators = seams.locators(source, "dcc_finish_seam_edges") if seams else {}
            panels = seams.locators(source, "dcc_finish_seam_panels") if seams else {}
            scoped = bool(locators or panels)
            if scoped and graph.mode != "RENDER" and not equivalent_geometry(scene, source, inst):
                seams.render_equivalent = False
            slots = [slot.material for slot in obj.material_slots]
            row["materials"] = [matkey(mat) for mat in slots if mat]
            mats.update({matkey(mat): mat for mat in slots if mat})
            cachekey = (obj.as_pointer(), tuple(row["materials"]), ident if scoped else None)
            if cachekey not in cached:
                mesh = obj.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
                if mesh is None:
                    result["unsupported"].append(dict(id=ident, reason="evaluated mesh unavailable"))
                    missing.append(ident)
                else:
                    try:
                        boundaries, edge_uses = polygon_edges(mesh) if scoped else (None, None)
                        triangles = source_triangles(mesh, slots, factor, coupling_apertures, boundaries,
                                                    seams, locators, scene.render.engine)
                        raw_proof = {raw["triangle_pid"]: raw for raw in triangles} if scoped else None
                        definition = source if source.modifiers or source.data is None else source.data
                        definition_key = (definition.as_pointer(), len(mesh.polygons))
                        # Identical triangle bytes can belong to independent native meshes.
                        token = writer.mesh("geometry@" + ident, raw_proof.values() if scoped else triangles)
                        geometry_id = f"{definition.bl_rna.identifier}:{native_id(definition)}:{len(mesh.polygons)}"
                        result["meshes"][token]["native_geometry_id"] = geometry_id
                        cached[cachekey] = token, len(mesh.polygons), definition_key
                        if scoped:
                            if render_visibility.get(ident) is True:
                                owner = result["organization"]["nodes"].get(ident, {})
                                identity = {field: owner[field] for field in ("uid", "sub_id") if field in owner}
                                seams.capture(row, mesh, factor, raw_proof, edge_uses, locators, panels, identity)
                            else:
                                seams.render_equivalent = False
                                seams.errors.append(dict(instance_path=ident, reason="Unproven Blender render visibility"))
                    finally:
                        obj.to_mesh_clear()
            if cachekey in cached:
                row["mesh"], count, definition_key = cached[cachekey]
                unique_faces[definition_key] = count
                if visible:
                    face_count += count
            if visible and graph.mode != "RENDER" and any(
                    mod.show_render != mod.show_viewport
                    or (mod.type == "SUBSURF" and mod.show_render and mod.render_levels != mod.levels)
                    for mod in source.modifiers):
                result["unsupported"].append(dict(id=ident, reason="render-specific modifier settings require render evaluation"))
                missing.append(ident)
        elif obj.type == "LIGHT":
            result["lights"].append(native_light(obj, row, transform, factor, render_visibility.get(ident),
                                                 scene.render.engine))
        elif obj.type in {"VOLUME", "POINTCLOUD", "CURVES", "GREASEPENCIL"}:
            result["unsupported"].append(dict(id=ident, reason="native rendered primitive needs evaluated geometry evidence"))
            missing.append(ident)
        result["objects"].append(row)
    result["materials"] = [describe(mat, writer.path.parent / (writer.path.stem + "-textures")) for mat in mats.values()]
    if coupling_apertures:
        aperture_sidecar(writer, view_layer.objects, render_visibility)
    version = bpy.app.version_string
    if seams:
        if evaluation_context(bpy.context.scene, bpy.context.view_layer, graph) != initial_context or bpy.data.is_dirty:
            raise ValueError("Blender context or source changed during native seam export")
        equivalent = bool(seams.observed_objects) and seams.render_equivalent
        seams.write(writer, version, dict(initial_context, render_equivalent=equivalent))
    writer.finish(census, face_count, native_visible, sum(unique_faces.values()), missing,
                  dict(host_version=version, view_layer=view_layer.name, depsgraph_mode=graph.mode))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument("--finish-seams-json")
    parser.add_argument("--coupling-apertures", action="store_true")
    options = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    raw_finish = options.finish_seams_json or os.environ.get("DCC_FINISH_SEAMS")
    run(options.output, finish_seams=json.loads(raw_finish) if raw_finish else None,
        coupling_apertures=options.coupling_apertures or os.environ.get("DCC_COUPLING_APERTURES") == "1")
