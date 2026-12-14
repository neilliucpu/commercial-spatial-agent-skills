"""Compare whole frames and details, review image evidence, and read V-Ray inputs."""

import argparse
import codecs
import hashlib
import io
import json
from pathlib import Path
import re
import sys

import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageOps

from task_guard import causal_issues, finding_is_concrete


def observed(value):
    return finding_is_concrete(value) is None


START = re.compile(rb"^\s*([A-Za-z]\w*)\s+(\S+)\s*\{(.*)$")
INCLUDE = re.compile(rb'^\s*#include\s+"([^"\r\n]+)"')
FIELD = re.compile(r'([A-Za-z]\w*)\s*=\s*((?:"(?:[^"\\]|\\.)*"|[^";])*);', re.S)
VECTOR = re.compile(r"Vector\(([^()]*)\)")
WARNING = re.compile(r"\bwarning\b(?=\s*:)|unsupported bump type|(?:bitmap|texture).{0,180}(?:failed to load|missing)|failed uploading|cannot find (?:bitmap|texture)", re.I)
FATAL = re.compile(r"\bfatal\b|\berror\s*:", re.I)


def family(kind, fields):
    if kind.startswith("Light") or kind == "SunLight" or (kind == "VRayScene" and fields.get("add_nodes") == "0"):
        return "lighting"
    if kind == "CameraPhysical":
        return "camera"
    if kind.startswith(("RenderView", "Camera", "Geom", "Node", "VRayScene", "Instancer")):
        return "geometry"
    if kind.startswith(("BRDF", "Mtl", "Tex", "RawBitmap", "Bitmap", "UVW")):
        return "material"
    if kind.startswith(("SettingsColorMapping", "SettingsVFB", "SettingsCamera", "SettingsRenderView")):
        return "display"
    return "technical"


def props(block):
    return {match[1]: re.sub(r"\s*([(),])\s*", r"\1", " ".join(match[2].split())) if '"' not in match[2] else match[2].strip()
            for match in FIELD.finditer(block.decode("utf-8-sig"))}


def read_scene(path):
    source = hashlib.sha256()
    statements = []
    current = None
    with path.open("rb") as stream:
        for line_number, line in enumerate(stream, 1):
            source.update(line)
            if line_number == 1:
                line = line.removeprefix(b"\xef\xbb\xbf")
            if current is None:
                if child := INCLUDE.match(line):
                    statements.append(child[1].decode("utf-8"))
                    continue
                match = START.match(line[:8192])
                if not match:
                    continue
                kind, name = [part.decode("utf-8") for part in match.groups()[:2]]
                rest = line[match.start(3):]
                capture = not kind.startswith(("Geom", "Node", "Instancer", "RawBitmap"))
                current = (kind, name, hashlib.sha256(), [] if capture else None)
                line = rest
            kind, name, digest, captured = current
            tail = line.rstrip()
            # V-Ray exported blocks end at a closing brace, including compact audit overrides.
            close = tail.endswith(b"}") and not tail.lstrip().startswith(b"//")
            if close:
                line = tail[:-1]
            digest.update(line)
            if captured is not None:
                captured.append(line)
            if close:
                body = b"".join(captured) if captured is not None else b""
                fields = props(body) if captured is not None else {"body_sha256": digest.hexdigest()}
                if body and not fields and b"=" in body:
                    fields["unparsed_sha256"] = digest.hexdigest()
                statements.append((kind, name, fields))
                current = None
    if current:
        raise ValueError(f"Unclosed V-Ray declaration: {path.name} {current[1]}")
    return source.hexdigest(), statements


def translation(value, millimeters):
    if not value or not value.startswith("Transform(Matrix(") or millimeters is None:
        return None
    vectors = VECTOR.findall(value)
    if len(vectors) != 4:
        return None
    return [round(float(v) * millimeters, 3) for v in vectors[3].split(",")]


def snap(path, cache):
    files, inventory, missing = {}, {}, set()

    def visit(path, namespace, stack):
        if path in stack:
            raise ValueError(f"Circular scene dependency: {path}")
        if not path.is_file():
            missing.add(str(path))
            return
        if path not in cache:
            cache[path] = read_scene(path)
        hash_value, statements = cache[path]
        files[str(path)] = hash_value
        for statement in statements:
            if isinstance(statement, str):
                visit((path.parent / statement).resolve(), namespace, (*stack, path))
                continue
            kind, name, fields = statement
            key = f"{namespace}{kind} {name}"
            plugin = inventory.setdefault(key, {"kind": kind, "name": name, "fields": {}, "space": namespace})
            plugin["fields"].update(fields)
            if kind == "VRayScene" and "filepath" in fields:
                plugin["declared_in"] = str(path)
    visit(path.resolve(), "", ())
    # Resolve final proxy bindings after the include stack applied overrides.
    done = set()
    while True:
        proxies = [(key, plugin) for key, plugin in inventory.items()
                   if key not in done and plugin["kind"] == "VRayScene" and plugin["fields"].get("filepath")]
        if not proxies:
            break
        for key, plugin in proxies:
            done.add(key)
            location = Path(plugin["fields"]["filepath"].strip('"'))
            if not location.is_absolute():
                location = Path(plugin["declared_in"]).parent / location
            visit(location.resolve(), key + "/", (path.resolve(),))
            if len(inventory) > 200_000 or key.count("VRayScene ") > 12:
                raise ValueError("Unsupported nested scene graph. Use a checked direct export for this stage.")
    scale = next((p["fields"].get("meters_scale") for p in inventory.values()
                  if p["kind"] == "SettingsUnitsInfo" and not p["space"]), None)
    return {"root": str(path.resolve()), "files": files, "missing": sorted(missing), "inventory": inventory,
            "millimeters_per_unit": float(scale) * 1000 if scale is not None else None}


# Standalone may append several launches to the same log, with a memory footer after close.
LOG_PREFIX = re.compile(r"^\s*(?:\[[^\]\r\n]+\]\s*)*")
FRAME_START = re.compile(r"^Starting frame -?\d+\.?$", re.I)
LOG_CLOSE = re.compile(r"Closing log\s*-\s*(\d+) error\(s\),\s*(\d+) warning\(s\)\.?", re.I)


def log_evidence(log):
    notices, fatal_lines = [], []
    completion = None
    if log is None:
        return notices, completion
    data = log.read_bytes()
    encoding = "utf-16" if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
    started = False
    for number, line in enumerate(data.decode(encoding, errors="replace").splitlines(), 1):
        message = LOG_PREFIX.sub("", line).strip()
        config = message.startswith('Reading configuration from "')
        banner = message.startswith("V-Ray Standalone, version ")
        frame = FRAME_START.fullmatch(message)
        if config or (banner and started) or (completion is not None and (banner or frame)):
            started = False
            notices, fatal_lines = [], []
            completion = None
        if banner or frame:
            started = True
        if WARNING.search(line):
            notices.append({"line": number, "text": line[:400]})
        if FATAL.search(line):
            fatal_lines.append(number)
        if match := LOG_CLOSE.fullmatch(message):
            completion = {"errors": int(match[1]), "warnings": int(match[2]), "fatal_lines": fatal_lines}
    return notices, completion


def log_findings(log):
    return log_evidence(log)[0]


def log_completion(log):
    return log_evidence(log)[1]


def inspect(snapshot, log):
    notices, completion = log_evidence(log)
    lights, materials, unresolved = [], [], []
    for key, p in snapshot["inventory"].items():
        values = p["fields"]
        if p["kind"].startswith("Light") or p["kind"] == "SunLight":
            pos = translation(values.get("transform"), snapshot["millimeters_per_unit"])
            lights.append({"id": key, "placement_in_file_mm": pos, "nested_local_placement": bool(p["space"]),
                           "reflection_only_hint": values.get("affectDiffuse") in ("0", "false")
                           and (values.get("affectSpecular") not in ("0", "false") or values.get("affectReflections") not in ("0", "false")),
                           "controls": {n: values[n] for n in ("enabled", "intensity", "units", "transform", "directional", "affectDiffuse", "affectSpecular", "affectReflections", "invisible") if n in values}})
            if "transform" in values and pos is None:
                unresolved.append(key)
        if p["kind"] == "BRDFVRayMtl" and "sheen_glossiness" in values:
            materials.append({"id": key, "sheen_parameter": values["sheen_glossiness"],
                              "surface_mode": "roughness" if values.get("option_use_roughness") in ("1", "true") else "glossiness" if "option_use_roughness" in values else "not_declared"})
    return {"status": "readback", "files": snapshot["files"], "missing": snapshot["missing"],
            "millimeters_per_unit": snapshot["millimeters_per_unit"], "lights": lights, "sheen": materials,
            "unresolved_placements": unresolved, "review_notices": notices, "log_completion": completion}


def clean_reduction(old, new, field):
    try:
        if field == "enabled":
            return old in ("1", "true", None) and new in ("0", "false")
        return field in ("intensity", "intensity_multiplier", "multiplier") and float(new) < float(old)
    except (ValueError, TypeError):
        return False


def compare(accepted, candidate, allowed, clean):
    before, after = accepted["inventory"], candidate["inventory"]
    problems, changed = list(accepted["missing"] + candidate["missing"]), []
    if accepted["millimeters_per_unit"] != candidate["millimeters_per_unit"]:
        problems.append("Scene unit scale changed")
    relocated_files = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old and new and old["fields"] == new["fields"]:
            continue
        kind = (new or old)["kind"]
        values_a, values_b = (old or {}).get("fields", {}), (new or {}).get("fields", {})
        group = family(kind, values_b or values_a)
        fields = [field for field in sorted(values_a.keys() | values_b.keys()) if values_a.get(field) != values_b.get(field)]
        change = "add" if old is None else "remove" if new is None else "change"
        changed.append({"id": key, "family": group, "operation": change, "fields": fields})
        if group != allowed or group == "geometry":
            problems.append(f"Out of scope: {group} {key}")
        if clean:
            if kind == "VRayScene" and group == "lighting" and change == "change" and fields == ["filepath"]:
                relocated_files.append(key)
            elif group != "lighting" or not (change == "remove" or change == "change" and fields and
                                             all(clean_reduction(values_a.get(f), values_b.get(f), f) for f in fields)):
                problems.append(f"Clean lighting stage permits removal or a verified reduction: {key}")
    # An override can point at a copy containing only lower effective light intensities.
    # Verify the expanded changes. A path edit alone supplies no evidence of a reduction.
    for proxy in relocated_files:
        if not any(row["id"].startswith(f"{proxy}/") and row["id"] not in relocated_files for row in changed):
            problems.append(f"Proxy path changed without a read-back light reduction: {proxy}")
    if not changed:
        problems.append("Candidate has no declared scene change")
    roots = {role: {"path": version["root"], "sha256": version["files"].get(version["root"])}
             for role, version in (("accepted", accepted), ("candidate", candidate))}
    return {"status": "hold" if problems else "scope-eligible", "scope": allowed, "changes": changed, "problems": problems,
            "roots": roots, "dependencies": {
                role: signature_tree(snapshot["files"]) for role, snapshot in (("accepted", accepted), ("candidate", candidate))
            }}



REQUIRED = {
    "light": {"origin", "shape", "subject", "protected"},
    "full": {"subject", "materials", "reflections", "protected"},
    "generic": {"subject", "protected"},
}
ROLES = ("reference", "baseline", "candidate")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def signature_tree(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode("utf-8")).hexdigest()


def pixel_sha256(image):
    source = hashlib.sha256(f"{image.width}x{image.height}/canonical-display-rgb".encode("ascii"))
    source.update(image.tobytes())
    return source.hexdigest()


def ident(value):
    return value.strip().casefold() if isinstance(value, str) else ""


def tracked(path, stored_path=None):
    return {"path": str(stored_path if stored_path is not None else path), "sha256": digest(path)}


def display_image(path):
    with Image.open(path) as original:
        if "A" in original.getbands() and original.getchannel("A").getextrema()[0] < 255:
            raise ValueError(f"Export an opaque display image to compare: {path}")
        rgb = ImageOps.exif_transpose(original).convert("RGB")
        profile = original.info.get("icc_profile")
        if profile:
            return ImageCms.profileToProfile(rgb, ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                                             ImageCms.createProfile("sRGB"), outputMode="RGB")
        gamma = original.info.get("gamma")
        if gamma is not None and "srgb" not in original.info and abs(gamma - .45455) > .02:
            raise ValueError(f"Use an sRGB display export or an ICC profile: {path}")
        return rgb


def pixel_box(box, size):
    if not (isinstance(box, list) and len(box) == 4 and all(isinstance(n, (int, float)) for n in box)
            and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
        raise ValueError(f"Expected a normalized crop [x0,y0,x1,y1]: {box!r}")
    pixels = [round(value * size[i % 2]) for i, value in enumerate(box)]
    if pixels[0] >= pixels[2] or pixels[1] >= pixels[3]:
        raise ValueError(f"Empty crop at source size {size}: {box!r}")
    return pixels


def whole_image(images, out):
    preview_width, row_top = 460, 27
    previews = {role: img.copy() for role, img in images.items()}
    for img in previews.values():
        img.thumbnail((preview_width, preview_width), Image.Resampling.LANCZOS)
    sheet = Image.new("RGB", (len(images) * (preview_width + 8), max(img.height for img in previews.values()) + row_top), (25, 27, 31))
    label = ImageDraw.Draw(sheet)
    for i, (role, img) in enumerate(previews.items()):
        x = 4 + i * (preview_width + 8)
        label.text((x, 6), role, fill="white")
        sheet.paste(img, (x, row_top))
    file = out / "whole.jpg"
    sheet.save(file, quality=94, subsampling=0)
    return tracked(file, file.name)


def crop_region(images, boxes, folder):
    result = {}
    cropped = {}
    for role, img in images.items():
        rect = pixel_box(boxes.get(role, boxes["candidate"]), img.size)
        target = folder / f"{role}.png"
        cropped[role] = img.crop(rect)
        cropped[role].save(target)
        result[role] = {**tracked(target, target.relative_to(folder.parent)), "rect_px": rect}
    width, height = cropped["candidate"].size
    factor = min(1, 400 / width, 280 / height)
    width, height = max(1, round(width * factor)), max(1, round(height * factor))
    # Compare the same feature at the same display height. Keep each crop's proportions.
    aligned = {role: img.resize((max(1, round(img.width * height / img.height)), height),
                               Image.Resampling.LANCZOS) for role, img in cropped.items()}
    if max(img.width for img in aligned.values()) > 550:
        factor = 550 / max(img.width for img in aligned.values())
        aligned = {role: img.resize(tuple(max(1, round(edge * factor)) for edge in img.size),
                                   Image.Resampling.LANCZOS) for role, img in aligned.items()}
    row = Image.new("RGB", (sum(img.width + 8 for img in aligned.values()), max(img.height for img in aligned.values()) + 24), "#191d20")
    draw = ImageDraw.Draw(row)
    x = 0
    for role in ROLES:
        draw.text((x + 4, 5), role, fill="white")
        row.paste(aligned[role], (x + 4, 24))
        x += aligned[role].width + 8
    sheet = folder / "aligned.jpg"
    row.save(sheet, quality=94, subsampling=0)
    return result, tracked(sheet, sheet.relative_to(folder.parent))


def validated_plan(plan):
    for key in ("view", "stage", "goal", "accepted_id", "candidate_id", "operator", "reviewer"):
        if not ident(plan.get(key)):
            raise ValueError(f"Missing plan field: {key}")
    if ident(plan["operator"]) == ident(plan["reviewer"]):
        raise ValueError("The operator and reviewer must be different")
    if plan.get("mode") not in REQUIRED:
        raise ValueError("Review mode must be light, full or generic")
    if not isinstance(plan.get("native"), list):
        raise ValueError("Declare all native render or design evidence files, if applicable")
    if plan.get("intent", "revision") not in {"revision", "read-only-audit"}:
        raise ValueError("Intent must be revision or read-only-audit")
    if plan.get("intent", "revision") == "revision" and plan["accepted_id"] == plan["candidate_id"]:
        raise ValueError("A revision needs a candidate ID distinct from the accepted checkpoint")
    if ident(plan.get("engine")) == "vray":
        if not plan.get("native_scene"):
            raise ValueError("Give the V-Ray render input, including the override scene")
        if plan.get("intent", "revision") == "revision" and not (plan.get("base_scene") and plan.get("scene_scope", {}).get("family")):
            raise ValueError("A V-Ray revision needs the accepted scene and the allowed change scope")
    regions = plan.get("regions", {})
    missing = REQUIRED[plan["mode"]] - regions.keys()
    if missing:
        raise ValueError("Missing inspection regions: " + ", ".join(sorted(missing)))
    for name, boxes in regions.items():
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name) or name == "whole" or name.startswith("tile-"):
            raise ValueError(f"Invalid or reserved region name: {name}")
        if not isinstance(boxes, dict) or set(boxes) - set(ROLES) or not {"reference", "candidate"} <= boxes.keys():
            raise ValueError(f"Both reference and candidate crop rectangles are required for {name}")
    limits = plan.get("protection_limits", {})
    for name, limit in limits.items():
        if (name not in regions or not isinstance(limit, dict) or not ident(limit.get("reason"))
                or not isinstance(limit.get("max_mean_delta_e"), (float, int))
                or not 0 < limit["max_mean_delta_e"] <= 150):
            raise ValueError(f"Define a calibrated protection limit for named ROI {name}")
    if limits and plan.get("comparable_display_and_camera") is not True:
        raise ValueError("A hard ROI threshold needs a verified matching camera, registration and display transform")


def native_evidence(plan, base):
    native_paths = [(base / path).resolve(strict=True) for path in plan["native"]]
    native = {str(path): digest(path) for path in native_paths}
    notices, log_results = {}, {}
    for path in native_paths:
        if path.suffix.lower() == ".log":
            items, log_results[str(path)] = log_evidence(path)
            for item in items:
                key = signature_tree([str(path), item["text"]])[:14]
                notices[key] = {"file": str(path), **item}
    rooted_scene = None
    scope_result = None
    if scene_file := plan.get("native_scene"):
        cache = {}
        scene = snap(base / scene_file, cache)
        if scene["missing"]:
            raise ValueError("Resolve native scene dependencies: " + ", ".join(scene["missing"][:8]))
        native.update(scene["files"])
        rooted_scene = {"path": scene["root"], "sha256": scene["files"][scene["root"]],
                        "dependency_sha256": signature_tree(scene["files"])}
        if base_file := plan.get("base_scene"):
            before = snap(base / base_file, cache)
            native.update(before["files"])
            rules = plan["scene_scope"]
            scope_result = compare(before, scene, rules["family"], rules.get("clean_lighting", False))
            if "allowed_plugin_ids" in rules:
                unexpected = set(change["id"] for change in scope_result["changes"]) - set(rules["allowed_plugin_ids"])
                if unexpected:
                    scope_result["problems"].append("Undeclared native plugins changed: " + ", ".join(sorted(unexpected)))
                    scope_result["status"] = "hold"
    return ([{"path": name, "sha256": value} for name, value in native.items()],
            notices, log_results, rooted_scene, scope_result)


def regions_board(out, sheets, names):
    panels = [display_image(out / sheets[name]["path"]) for name in names]
    width, height = max(im.width for im in panels), sum(im.height + 22 for im in panels)
    board = Image.new("RGB", (width, height), "#191d20")
    layer = ImageDraw.Draw(board)
    y = 0
    for name, picture in zip(names, panels):
        layer.text((4, y + 4), name, fill="white")
        board.paste(picture, (0, y + 21))
        y += picture.height + 22
    board.thumbnail((1280, 1280))
    path = out / "required-regions.jpg"
    board.save(path, quality=94, subsampling=0)
    return tracked(path, path.name)


def prepare(plan_path, out):
    plan = load(plan_path)
    validated_plan(plan)
    base = plan_path.resolve().parent
    source_paths = {name: (base / plan[name]).resolve(strict=True) for name in ROLES}
    sources = {role: tracked(path) for role, path in source_paths.items()}
    images = {role: display_image(path) for role, path in source_paths.items()}
    for role, image in images.items():
        sources[role]["pixel_sha256"] = pixel_sha256(image)
    if plan.get("intent", "revision") == "revision":
        if sources["reference"]["pixel_sha256"] == sources["candidate"]["pixel_sha256"]:
            raise ValueError("Candidate pixels are identical to the reference. Use the actual native output.")
        if sources["baseline"]["pixel_sha256"] == sources["candidate"]["pixel_sha256"]:
            raise ValueError("Revision has the same decoded pixels as baseline")
    if plan.get("protection_limits") and images["baseline"].size != images["candidate"].size:
        raise ValueError("Calibrated protected regions need equal native display resolution")
    for boxes in plan["regions"].values():
        for role, img in images.items():
            pixel_box(boxes.get(role, boxes["candidate"]), img.size)
    native, notices, log_results, rooted_scene, scope_result = native_evidence(plan, base)
    out.mkdir(parents=True, exist_ok=False)
    masks = dict(plan["regions"])
    for row in range(3):
        for col in range(3):
            box = [col / 3, row / 3, (col + 1) / 3, (row + 1) / 3]
            masks[f"tile-{row+1}-{col+1}"] = {role: box for role in ROLES}
    crops, sheets = {}, {}
    for name, boxes in masks.items():
        folder = out / name
        folder.mkdir()
        crops[name], sheets[name] = crop_region(images, boxes, folder)
    signal_records, flags = [], []
    if plan.get("compare_pixels") or plan.get("protection_limits"):
        signal = inspect_regions(images["baseline"], images["candidate"], plan["regions"])
        metrics_path = out / "scene-metrics.json"
        write(metrics_path, signal)
        signal_records.append(tracked(metrics_path, metrics_path.name))
        flags = signal["flags"]
        if flags:
            annotated_path = out / "candidate-marked.png"
            marked_preview(images["candidate"], flags, annotated_path)
            signal_records.append(tracked(annotated_path, annotated_path.name))
    bundle = {
        "schema": "visual-review/2", "plan": plan, "plan_path": str(plan_path.resolve()), "plan_sha256": digest(plan_path),
        "source": sources, "native": native, "overview": whole_image(images, out),
        "sizes": {role: list(img.size) for role, img in images.items()}, "crops": crops, "sheets": sheets,
        "regions_board": regions_board(out, sheets, plan["regions"]),
        "review_notices": notices, "log_results": log_results, "native_scene": rooted_scene, "scene_scope": scope_result,
        "signals": signal_records, "flags": flags,
    }
    bundle_path = out / "bundle.json"
    write(bundle_path, bundle)
    write(out / "review-template.json", {
        "bundle_sha256": digest(bundle_path), "reviewer": plan["reviewer"], "view": plan["view"],
        "stage": plan["stage"], "candidate_id": plan["candidate_id"], "accepted_id": plan["accepted_id"],
        "candidate_pixel_sha256": sources["candidate"]["pixel_sha256"],
        "observations": {name: {"result": "unseen", "finding": "", "bbox": rect} for name, rect in
                         [("whole", [0, 0, *images["candidate"].size]),
                          *((name, group["candidate"]["rect_px"]) for name, group in crops.items())]},
        "warning_review": {key: {"disposition": "unseen", "finding": ""} for key in notices},
        "flag_review": {row["id"]: {"disposition": "unseen", "finding": "", "bbox": row["bbox"]} for row in flags},
        "claims": [],
    })
    return {"status": "awaiting-review", "bundle_sha256": digest(bundle_path),
            "bundle": str(bundle_path), "observations_required": len(crops) + 1}


def intact(record, base):
    path = base / record["path"]
    return path.is_file() and digest(path) == record["sha256"]


def check(bundle_path, review_path, expected_plan=None):
    bundle, review = load(bundle_path), load(review_path)
    plan = bundle["plan"]
    validated_plan(plan)
    if bundle.get("schema") != "visual-review/2":
        raise ValueError("Unknown visual review bundle schema")
    base = bundle_path.resolve().parent
    problems = []
    plan_path = Path(bundle["plan_path"]).resolve()
    if (expected_plan and plan_path != expected_plan.resolve()) or load(plan_path) != plan or digest(plan_path) != bundle["plan_sha256"]:
        problems.append("Prepared evidence differs from the frozen visual plan")
    facts = {key: plan[key] for key in ("reviewer", "view", "stage", "candidate_id", "accepted_id")}
    if any(review.get(key) != value for key, value in facts.items()):
        problems.append("Review is assigned to a different reviewer, view, stage or version")
    if review.get("bundle_sha256") != digest(bundle_path):
        problems.append("Review refers to a different bundle or version")
    grid = {f"tile-{row}-{col}" for row in (1, 2, 3) for col in (1, 2, 3)}
    expected_crops = grid | plan["regions"].keys()
    if set(bundle["crops"]) != expected_crops:
        problems.append("Review bundle is missing required crop coverage")
    if set(bundle["source"]) != set(ROLES) or len(bundle["native"]) < len(plan["native"]) or set(bundle["sheets"]) != expected_crops:
        problems.append("Review bundle is missing native evidence or a comparison source")
    paths = {role: (plan_path.parent / plan[role]).resolve(strict=True) for role in ROLES}
    images = {role: display_image(path) for role, path in paths.items()}
    for role, path in paths.items():
        expected = {**tracked(path), "pixel_sha256": pixel_sha256(images[role])}
        if bundle["source"].get(role) != expected:
            problems.append(f"Prepared frame no longer matches actual input: {role}")
    candidate_pixels = pixel_sha256(images["candidate"])
    is_revision = plan.get("intent", "revision") == "revision"
    if is_revision and any(candidate_pixels == pixel_sha256(images[role]) for role in ("baseline", "reference")):
        problems.append("Revision pixels are identical to a comparison image")
    if review.get("candidate_pixel_sha256") != candidate_pixels:
        problems.append("Review does not bind the current candidate pixels")
    if plan["native"] or plan.get("native_scene"):
        native, notices, logs, scoped_scene, scope_result = native_evidence(plan, plan_path.parent)
        if (native, notices, logs, scoped_scene, scope_result) != (
            bundle["native"], bundle["review_notices"], bundle["log_results"], bundle["native_scene"], bundle["scene_scope"]
        ):
            problems.append("Prepared native evidence has changed since review")
    if bundle.get("scene_scope"):
        problems.extend(bundle["scene_scope"]["problems"])
    if ident(plan.get("engine")) == "vray":
        if not bundle.get("native_scene") or not bundle.get("log_results"):
            problems.append("V-Ray visual release needs the native scene graph and render log")
        for path, status in bundle.get("log_results", {}).items():
            if not status or status["errors"] or status["fatal_lines"]:
                problems.append(f"Render completion is missing or failed: {path}")
    all_records = [*bundle["source"].values(), *bundle["native"], bundle["overview"], bundle["regions_board"],
                   *bundle["sheets"].values(), *bundle["signals"]]
    for group in bundle["crops"].values():
        if set(group) != set(ROLES):
            problems.append("At least one region is missing a source image")
        all_records.extend(group.values())
    problems.extend(f"Evidence changed or went missing: {item['path']}" for item in all_records if not intact(item, base))
    records = review.get("observations", {})
    if not isinstance(records, dict):
        records = {}
    pass_findings = set()
    for name in sorted(expected_crops | {"whole"}):
        seen = records.get(name) or {}
        if not isinstance(seen, dict) or not observed(seen.get("finding")) or seen.get("result") not in ("pass", "fail"):
            problems.append(f"Missing visual observation: {name}")
            continue
        bounds = [0, 0, *bundle["sizes"]["candidate"]] if name == "whole" else bundle["crops"].get(name, {}).get("candidate", {}).get("rect_px")
        if not located_in(seen.get("bbox"), bounds):
            problems.append(f"Observation needs a valid location: {name}")
        if seen["result"] == "fail":
            problems.append(f"Visual failure at {name}: {seen['finding']}")
        elif ident(seen["finding"]) in pass_findings:
            problems.append(f"Repeated approval text needs a separate visual observation: {name}")
        else:
            pass_findings.add(ident(seen["finding"]))
    warned = review.get("warning_review", {})
    for key in bundle.get("review_notices", {}):
        item = warned.get(key, {})
        if item.get("disposition") not in ("out-of-scope", "expected") or not observed(item.get("finding")):
            problems.append(f"Unresolved render warning: {key}")
    if plan.get("compare_pixels") or plan.get("protection_limits"):
        signal = inspect_regions(images["baseline"], images["candidate"], plan["regions"])
        if signal["flags"] != bundle["flags"]:
            problems.append("Pixel inspection signals differ from the prepared set")
        review_flags = review.get("flag_review", {})
        for row in signal["flags"]:
            item = review_flags.get(row["id"], {})
            if (item.get("disposition") != "explained" or not observed(item.get("finding"))
                    or not located_in(item.get("bbox"), row["bbox"])):
                problems.append(f"Unresolved image inspection signal: {row['id']}")
        for name, limit in plan.get("protection_limits", {}).items():
            value = signal["regions"][name]["mean_delta_e"]
            if images["baseline"].size != images["candidate"].size or value is None or value > limit["max_mean_delta_e"]:
                problems.append(f"Protected region failed its calibrated delta-E limit: {name} ({value})")
    problems.extend(causal_issues(review.get("claims", []), {record["sha256"] for record in all_records}))
    status = "hold" if problems else "eligible-for-stage-release" if is_revision else "audit-complete"
    return {"status": status, **facts, "checks": len(expected_crops) + 1,
            "plan_sha256": bundle["plan_sha256"], "review_sha256": digest(review_path),
            "bundle_sha256": digest(bundle_path), "native_scene": bundle.get("native_scene"),
            "baseline": bundle["source"]["baseline"], "problems": problems}


def located_in(rect, bounds):
    return (isinstance(rect, list) and len(rect) == 4 and all(type(v) is int for v in rect) and bounds
            and bounds[0] <= rect[0] < rect[2] <= bounds[2] and bounds[1] <= rect[1] < rect[3] <= bounds[3])



LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
DISPLAY_XYZ = np.array([[.4124564, .3575761, .1804375],
                        [.2126729, .7151522, .0721750],
                        [.0193339, .1191920, .9503041]], dtype=np.float32)


def rgb(image):
    return np.asarray(image, dtype=np.float32) / 255


def linear_rgb(pixels):
    return np.where(pixels <= 0.04045, pixels / 12.92, ((pixels + .055) / 1.055) ** 2.4)


def cie_lab(pixels):
    scaled_xyz = (linear_rgb(pixels) @ DISPLAY_XYZ.T) / np.array([.95047, 1, 1.08883], dtype=np.float32)
    transformed = np.where(scaled_xyz > 216 / 24389, np.cbrt(scaled_xyz), (scaled_xyz * (24389 / 27) + 16) / 116)
    x, y, z = np.moveaxis(transformed, -1, 0)
    return np.stack((116 * y - 16, 500 * (x - y), 200 * (y - z)), axis=-1)


def image_stats(pixels):
    linear = linear_rgb(pixels)
    luma = linear @ LUMA
    black, low, mid, high = np.percentile(luma, (1, 10, 50, 90))
    return {"p1_linear_y": float(black), "p10_linear_y": float(low), "p50_linear_y": float(mid), "p90_linear_y": float(high),
            "span_ev": float(np.log2((high + .0001) / (low + .0001))),
            "mean_chroma": float((pixels.max(axis=2) - pixels.min(axis=2)).mean())}


def texture_signal(image):
    if min(image.size) < 32:
        return None
    gray = image.convert("L")
    low = np.asarray(gray.filter(ImageFilter.GaussianBlur(3)), dtype=np.float32)
    high = np.asarray(gray, dtype=np.float32) - low
    h, w = high.shape
    tapered = high * np.hanning(h)[:, None] * np.hanning(w)[None, :]
    spectrum = np.fft.rfft2(tapered, (2*h, 2*w), axes=(0, 1))
    ac = np.fft.irfft2(np.abs(spectrum) ** 2, (2*h, 2*w), axes=(0, 1))
    if ac[0, 0] <= 1e-7:
        return {"axis": None, "lag_px": None, "peak": 0.0, "fine_detail_rms": 0.0}
    horizontal, vertical = ac[0, 8:w//2], ac[8:h//2, 0]
    axis, values = ("x", horizontal) if horizontal.max() >= vertical.max() else ("y", vertical)
    strongest = int(np.argmax(values))
    return {"axis": axis, "lag_px": strongest + 8, "peak": float(values[strongest] / ac[0, 0]),
            "fine_detail_rms": float(np.sqrt((high * high).mean()) / 255)}


def inspect_regions(base_image, candidate_image, rois):
    baseline, candidate = rgb(base_image), rgb(candidate_image)
    native_registered = base_image.size == candidate_image.size
    region_stats, ranked = {}, []
    grid = {f"tile-{row+1}-{col+1}": [col / 3, row / 3, (col+1) / 3, (row+1) / 3]
            for row in range(3) for col in range(3)}
    full_grid = {name: {"candidate": area} for name, area in grid.items()}
    for name, boxes in (full_grid | rois).items():
        bounds = pixel_box(boxes["candidate"], candidate_image.size)
        old_bounds = pixel_box(boxes.get("baseline", boxes["candidate"]), base_image.size)
        x0, y0, x1, y1 = bounds
        bx0, by0, bx1, by1 = old_bounds
        new = candidate[y0:y1, x0:x1]
        old = baseline[by0:by1, bx0:bx1]
        comparable = native_registered and bounds == old_bounds
        if comparable:
            delta = np.abs(new - old).max(axis=2)
            colour_change = cie_lab(new) - cie_lab(old)
            mean_delta_e = float(np.linalg.norm(colour_change, axis=2).mean())
            peak = float(np.percentile(delta, 98))
            # Rank patches that grew brighter and nearly neutral, including gray highlights in a dark room.
            rise = (new - old).mean(axis=2)
            neutral_rise = (rise > .06) & (np.ptp(new, axis=2) < .13)
            bright_block_hint = float(neutral_rise.mean())
        else:
            mean_delta_e, peak, bright_block_hint = None, None, None
        data = {"region": name, "bbox": bounds, "p98_abs_rgb_delta": peak, "mean_delta_e": mean_delta_e,
                "neutral_brightening_fraction": bright_block_hint,
                "baseline": image_stats(old), "candidate": image_stats(new)}
        if name in rois:
            data["repeat_and_fine_detail_hint"] = {"baseline": texture_signal(base_image.crop(old_bounds)),
                                                 "candidate": texture_signal(candidate_image.crop(bounds))}
        region_stats[name] = data
        if name in grid and peak is not None and peak > .04:
            ranked.append({"id": f"changed-{name}", "region": name, "bbox": bounds,
                           "p98_abs_rgb_delta": peak, "priority": peak + bright_block_hint})
    ranked.sort(key=lambda row: row["priority"], reverse=True)
    brightened = [{"id": f"neutral-rise-{name}", "region": name, "bbox": row["bbox"],
                  "changed_pixel_fraction": row["neutral_brightening_fraction"]} for name, row in region_stats.items()
                 if name in rois and (row["neutral_brightening_fraction"] or 0) > .013]
    return {"interpretation": "inspection hints, except explicitly calibrated protected limits",
            "same_native_size": native_registered, "global_baseline": image_stats(baseline), "global_candidate": image_stats(candidate),
            "regions": region_stats, "flags": ranked[:4] + brightened}


def marked_preview(image, regions, path):
    mark = image.copy()
    draw = ImageDraw.Draw(mark)
    for row in regions:
        x0, y0, x1, y1 = row["bbox"]
        draw.ellipse((x0, y0, x1-1, y1-1), outline="#e64554", width=max(1, mark.width // 300))
        draw.text((x0 + 5, y0 + 5), row["id"], fill="#e64554", stroke_width=1, stroke_fill="#212121")
    mark.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
    with path.open("xb") as stream:
        mark.save(stream, format="PNG")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    make = actions.add_parser("prepare", help="Build whole and named close-up evidence")
    make.add_argument("plan", type=Path)
    make.add_argument("output", type=Path)
    review = actions.add_parser("check", help="Check stage-bound review and recompute all protected evidence")
    review.add_argument("bundle", type=Path)
    review.add_argument("review", type=Path)
    read = actions.add_parser("native-read", help="Read supported V-Ray lighting and material facts")
    read.add_argument("scene", type=Path)
    read.add_argument("--log", type=Path)
    diff = actions.add_parser("native-diff", help="Compare scene dependencies and approved change type")
    diff.add_argument("accepted", type=Path)
    diff.add_argument("candidate", type=Path)
    diff.add_argument("--family", required=True, choices=("lighting", "material", "camera", "display", "technical"))
    diff.add_argument("--clean-lighting", action="store_true")
    signals = actions.add_parser("signals", help="Read-only image comparison metrics, without a release verdict")
    signals.add_argument("baseline", type=Path)
    signals.add_argument("candidate", type=Path)
    signals.add_argument("--regions", type=Path)
    signals.add_argument("--mark", type=Path)
    args = cli.parse_args()
    try:
        if args.action == "prepare":
            result = prepare(args.plan, args.output)
        elif args.action == "check":
            result = check(args.bundle, args.review)
        elif args.action == "native-read":
            result = inspect(snap(args.scene, {}), args.log)
        elif args.action == "native-diff":
            cache = {}
            result = compare(snap(args.accepted, cache), snap(args.candidate, cache), args.family, args.clean_lighting)
        else:
            candidate = display_image(args.candidate)
            result = inspect_regions(display_image(args.baseline), candidate, load(args.regions) if args.regions else {})
            if args.mark:
                marked_preview(candidate, result["flags"], args.mark)
    except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
        result = {"status": "hold", "problems": [str(exc)]}
    print(json.dumps(result, ensure_ascii=False))
    return int(result.get("status") == "hold")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
