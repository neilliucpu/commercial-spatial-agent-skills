"""Verify provenance for one approved SU, Max or Blender still-render attempt."""

import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from evidence import digest, keys, num, resolve, vec


JOB = "dcc-render-job/1"
EXPORT = "dcc-render-export/1"
APPROVAL = "dcc-render-approval/1"
RECEIPT = "dcc-render-receipt/1"
COMPARISON = "dcc-render-comparison/1"
COMPARISON_NATIVE = "dcc-render-comparison-native/1"
ENGINE = {"cpu": "0", "cuda": "5", "rtx": "7"}
CUDA_DEVICE_MODES = ("cpu", "gpu", "hybrid")
FORMATS = {"su": ".skp", "max": ".max", "blender": ".blend"}
ADAPTERS = {
    "su": {"su-standalone"},
    "max": {"max-standalone", "max-spa"},
    "blender": {"blender-background"},
}
DIRECT = {"max-spa", "blender-background"}
PNG_PYTHON = Path(os.environ.get("DCC_PYTHON", sys.executable))
SHA = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
INCLUDE = re.compile(r'^\s*#\s*include\s+"([^"]+)"\s*;?\s*(?://.*)?$')
DIRECTIVE = re.compile(r"^\s*#\s*(?:include|define|if|ifdef|ifndef|else|endif|pragma)\b", re.I)
ASSIGN = re.compile(r'(?:^|[;{}])\s*([A-Za-z_]\w*)\s*=\s*("(?:[^"\r\n]*)"|[^;{}\r\n]+)(?=\s*;|$)')
FILE_KEY = re.compile(r"(?:^|_)(?:file(?:name|path)?|path|lut)(?:_|$)")
FILE_FIELDS = {
    "file", "filename", "filepath", "file_name", "file_path", "ies_file", "ies_filename",
    "lens_file", "ocio_config_file", "override_filepath", "glare_image_path",
    "glare_obstacle_image_path", "lut_file", "cache_file", "map_file", "texture_path",
}
OUTPUT_FIELDS = {"img_file", "auto_save_file", "save_file", "output_file", "output_filename",
                 "output_path", "img_rawfile_name", "img_deepfile_name", "img_file_path",
                 "file_out", "filename_out"}
OPAQUE_ASSETS = {".usd", ".usda", ".usdc", ".usdz", ".ifl", ".ocio", ".ass", ".abc",
                 ".max", ".skp", ".blend", ".tx", ".sim"}


def _json_file(path):
    raw = path.read_bytes()
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value, hashlib.sha256(raw).hexdigest()


def file_ref(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Expected regular file: {path}")
    return {"path": str(path), "sha256": digest(path)}


def _absolute(root, filename):
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Missing job file path")
    return resolve(root, filename)


def _ref(root, value):
    if not isinstance(value, dict) or not SHA.fullmatch(str(value.get("sha256", ""))):
        raise ValueError("Job file reference lacks valid SHA-256")
    return {"path": str(_absolute(root, value["path"])), "sha256": value["sha256"]}


def _check(ref):
    if file_ref(ref["path"]) != ref:
        raise ValueError(f"Job evidence SHA-256 mismatch: {ref['path']}")
    return Path(ref["path"])


def write_once(path, value):
    """Publish complete data without overwriting another attempt's receipt."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f".{path.name}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _comparison_plan(root, plans, occupied):
    if not isinstance(plans, list):
        raise ValueError("Per-view comparison plan must be a list")
    result = {}
    for plan in plans:
        kind = plan["kind"]
        common = {"kind", "proof_path"}
        if kind == "hdri_orientation" and set(plan) == common | {"baseline_receipt", "delta_deg", "observations"}:
            delta = plan["delta_deg"]
            if not num(delta) or not 0.01 <= abs(delta) < 180:
                raise ValueError("HDRI comparison requires signed approved horizontal angle delta")
            observations = plan["observations"]
            if not isinstance(observations, list) or len(observations) != 2:
                raise ValueError("HDRI comparison requires two pinned native readbacks in job")
            observations = [_ref(root, ref) for ref in observations]
            if observations[0]["path"] == observations[1]["path"]:
                raise ValueError("HDRI comparison readbacks must use distinct paths")
            plan = {**plan, "baseline_receipt": _ref(root, plan["baseline_receipt"]), "observations": observations}
        elif kind == "same_frame_lut" and set(plan) == common | {"lut", "input_space", "observation"}:
            if plan["input_space"] != "display-referred-srgb":
                raise ValueError("Same-frame LUT requires approved display-referred sRGB input")
            plan = {**plan, "lut": _ref(root, plan["lut"]), "observation": _ref(root, plan["observation"])}
        else:
            raise ValueError("Unknown or incomplete per-view comparison plan")
        path = _absolute(root, plan["proof_path"])
        if kind in result or path in occupied or path.suffix.lower() != ".json":
            raise ValueError("Duplicate comparison kind or path, or invalid proof format")
        occupied.add(path)
        result[kind] = {**plan, "proof_path": str(path)}
    return result


def _comparison_qa():
    path = Path(__file__).resolve().parents[2] / "commercial-interior-lighting" / "scripts" / "render_qa.py"
    spec = importlib.util.spec_from_file_location("dcc_render_comparison_qa", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (ImportError, OSError) as exc:
        raise ValueError("Unable to load image review module required for per-view comparison") from exc
    return module


def _camera(value):
    if not isinstance(value, dict) or not isinstance(value.get("name"), str) or not value["name"].strip():
        raise ValueError("Camera lacks native Scene name")
    camera = {field: value[field] for field in ("name", "eye", "target", "up", "perspective")}
    if (not all(vec(camera[key], 3) for key in ("eye", "target", "up"))
            or math.dist(camera["eye"], camera["target"]) < 1e-8
            or not math.isclose(math.hypot(*camera["up"]), 1, abs_tol=1e-5)
            or type(camera["perspective"]) is not bool):
        raise ValueError("Invalid native camera coordinates or projection")
    if camera["perspective"]:
        fov = value.get("fov")
        axis = value.get("fov_axis", "vertical")
        if not num(fov) or not 0 < fov < 180 or axis not in ("horizontal", "vertical"):
            raise ValueError("Perspective camera lacks valid FOV and axis")
        camera.update(fov=fov, fov_axis=axis)
    else:
        height = value.get("height")
        if not num(height) or height <= 0:
            raise ValueError("Orthographic camera lacks valid height")
        camera["height"] = height
    if value.keys() - (camera.keys() | {"fov_axis"}):
        raise ValueError("Camera contains fields unverifiable by current gate")
    return camera


def _same_camera(actual, approved):
    actual = _camera(actual)
    if actual.keys() != approved.keys():
        return False
    for key, value in approved.items():
        if isinstance(value, list):
            if not all(math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-5)
                       for a, b in zip(actual[key], value)):
                return False
        elif num(value):
            if not math.isclose(actual[key], value, rel_tol=1e-8, abs_tol=1e-5):
                return False
        elif actual[key] != value:
            return False
    return True


def _settings(value):
    required = {"width", "height", "engine"}
    if not isinstance(value, dict) or not required <= value.keys() <= required | {"max_time", "noise", "cuda_device_mode"}:
        raise ValueError("Job must lock resolution, engine, and supported render parameters")
    width, height, engine = value["width"], value["height"], value["engine"]
    if (any(type(side) is not int or not 16 <= side <= 16384 for side in (width, height))
            or width * height > 64_000_000 or not isinstance(engine, str) or engine not in ENGINE):
        raise ValueError("Invalid job resolution or V-Ray engine")
    if "cuda_device_mode" in value and (engine != "cuda" or value["cuda_device_mode"] not in CUDA_DEVICE_MODES):
        raise ValueError("cuda_device_mode applies only to CUDA jobs and must be cpu, gpu, or hybrid")
    for key in ("max_time", "noise"):
        if key in value and (not num(value[key]) or value[key] <= 0):
            raise ValueError("Invalid job parameter: " + key)
    return dict(value)


def _su_renderer_modes(settings):
    engine = settings["engine"]
    if engine != "cuda":
        return [engine]
    if "cuda_device_mode" in settings:
        return ["cuda-" + settings["cuda_device_mode"]]
    return ["cuda-" + mode for mode in CUDA_DEVICE_MODES]


def _native_values(value):
    if isinstance(value, dict):
        return all(isinstance(key, str) and key and _native_values(item) for key, item in value.items())
    if isinstance(value, list):
        return all(_native_values(item) for item in value)
    return type(value) is bool or isinstance(value, str) or num(value)


def _same_readback(actual, approved):
    if isinstance(approved, dict):
        return isinstance(actual, dict) and actual.keys() == approved.keys() and all(
            _same_readback(actual[key], item) for key, item in approved.items()
        )
    if isinstance(approved, list):
        return isinstance(actual, list) and len(actual) == len(approved) and all(
            _same_readback(left, right) for left, right in zip(actual, approved)
        )
    if num(approved):
        return num(actual) and math.isclose(actual, approved, rel_tol=1e-8, abs_tol=1e-5)
    return type(actual) is type(approved) and actual == approved


def _job_camera(adapter, value):
    if adapter == "su-standalone":
        return _camera(value)
    size = 16 if adapter == "blender-background" else 12
    if (not isinstance(value, dict) or value.keys() != {"name", "matrix", "projection", "optics"}
            or not isinstance(value["name"], str) or not value["name"].strip() or not vec(value["matrix"], size)
            or value["projection"] not in ("perspective", "orthographic")
            or not isinstance(value["optics"], dict) or not value["optics"] or not _native_values(value["optics"])):
        raise ValueError("Camera lacks valid native matrix, projection, and optics fields")
    return value


def _job_settings(adapter, value):
    if adapter == "su-standalone":
        return _settings(value)
    required = {"width", "height", "engine", "native"}
    if adapter == "max-standalone":
        required |= {"threads", "preset"}
    if adapter == "blender-background":
        required |= {"scene", "view_layer", "frame"}
    if not isinstance(value, dict) or value.keys() != required:
        raise ValueError("Job lacks complete approved settings for this adapter")
    _settings({"width": value["width"], "height": value["height"], "engine": "cpu"})
    if not isinstance(value["native"], dict) or not value["native"] or not _native_values(value["native"]):
        raise ValueError("Job lacks valid native parameter readback contract")
    if adapter == "max-standalone" and (
        value["engine"] != "cpu" or type(value["threads"]) is not int or not 1 <= value["threads"] <= 256
        or value["preset"] not in ("draft", "preview", "final")
    ):
        raise ValueError("Max Standalone accepts only registered V-Ray CPU parameters")
    if adapter == "max-spa" and value["engine"] != "vray":
        raise ValueError("Max SPA formal rendering requires V-Ray")
    if adapter == "blender-background" and (
        value["engine"] not in ("CYCLES", "BLENDER_EEVEE") or type(value["frame"]) is not int
        or not all(isinstance(value[key], str) and value[key].strip() for key in ("scene", "view_layer"))
    ):
        raise ValueError("Blender job lacks scene, view_layer, frame, or supported engine")
    return value


def max_camera(rt, camera):
    """Snapshot the original node/optics as used by Max; translation uses system units."""
    camera_class = re.sub(r"[^a-z0-9]", "", str(rt.classOf(camera)).lower())
    if camera_class in ("physical", "physicalcamera"):
        if not rt.isProperty(camera, "specify_fov") or not camera.specify_fov:
            raise ValueError("Auto-driven physical camera FOV is not yet verified")
    elif camera_class not in ("freecamera", "targetcamera", "standardcamera"):
        raise ValueError("Current Max still adapter cannot verify optical parameters for this camera class")
    if rt.isProperty(camera, "orthoProjection") and camera.orthoProjection:
        raise ValueError("Current Max job has not verified orthographic projection width")
    matrix = camera.transform
    values = [float(coordinate) for index in range(1, 5)
              for coordinate in rt.getRow(matrix, index)]
    fov = float(camera.fov)
    if not math.isfinite(fov) or not 0 < fov < 180:
        raise ValueError("Unable to read perspective FOV from current Max camera")
    return _job_camera("max-spa", {"name": str(camera.name), "matrix": values,
                                   "projection": "perspective", "optics": {"fov": fov}})


def _camera_matches(view, value):
    adapter = view["adapter"]
    return (_same_camera(value, view["camera"]) if adapter == "su-standalone"
            else _same_readback(_job_camera(adapter, value), view["camera"]))


def _resolve_asset(scene_dir, current_dir, value):
    if re.search(r'[%$<>?#*]|://', value):
        raise ValueError(f"Unresolvable dynamic V-Ray dependency path: {value}")
    path = Path(value)
    if path.drive and not path.is_absolute():
        raise ValueError(f"Ambiguous drive-relative V-Ray dependency path: {value}")
    choices = {resolve(root, value) for root in (current_dir, scene_dir)}
    found = {choice for choice in choices if choice.is_file()}
    if len(found) != 1:
        raise ValueError(f"Missing or ambiguous V-Ray dependency: {value}")
    return found.pop()


def _references(path):
    """Read literal includes and supported asset fields from a native V-Ray text export."""
    block_comment = False
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            stripped = line.lstrip()
            if block_comment:
                if "*/" not in stripped:
                    continue
                stripped = stripped.split("*/", 1)[1].lstrip()
                block_comment = False
            if stripped.startswith("/*"):
                if "*/" not in stripped:
                    block_comment = True
                    continue
                stripped = stripped.split("*/", 1)[1].lstrip()
            if stripped.startswith("//"):
                continue
            if DIRECTIVE.match(stripped):
                include = INCLUDE.fullmatch(stripped.rstrip())
                if not include:
                    raise ValueError(f"Unverifiable V-Ray preprocessor directive: {path.name}")
                yield include[1], True
                continue
            if "=" not in stripped:
                continue
            lower = stripped.lower()
            if not any(token in lower for token in ("file", "path", "lut")):
                continue
            for entry in ASSIGN.finditer(stripped):
                key, raw = entry[1].lower(), entry[2].strip()
                if key not in FILE_FIELDS and key not in OUTPUT_FIELDS and not FILE_KEY.search(key):
                    continue
                if raw == '""':
                    continue
                if not raw.startswith('"') or not raw.endswith('"'):
                    if key in FILE_FIELDS or key in OUTPUT_FIELDS or '"' in raw:
                        raise ValueError(f"Non-literal V-Ray file reference cannot be verified: {key}")
                    # For example, img_rawFile and image-path feature switches are numbers.
                    continue
                value = raw[1:-1]
                if not value:
                    continue
                if key in OUTPUT_FIELDS:
                    raise ValueError(f"Formal export contains uncontrolled output path: {key}")
                if key == "usd_root_path" or key not in FILE_FIELDS:
                    raise ValueError(f"Unverifiable V-Ray file parameter: {key}")
                yield value, False


def dependencies_for(export_path):
    origin = Path(export_path).resolve(strict=True)
    if origin.suffix.lower() != ".vrscene":
        raise ValueError("SU formal render currently requires V-Ray text export")
    refs, visiting, visited = {}, set(), set()

    def walk(path):
        if path in visiting:
            raise ValueError(f"Cyclic V-Ray export reference: {path}")
        if path in visited:
            return
        visiting.add(path)
        for value, include in _references(path):
            asset = _resolve_asset(origin.parent, path.parent, value)
            suffix = asset.suffix.lower()
            if suffix in OPAQUE_ASSETS:
                raise ValueError(f"Internal references inside V-Ray asset cannot be verified: {asset.name}")
            if asset not in refs:
                refs[asset] = file_ref(asset)
            if include or suffix == ".vrscene":
                walk(asset)
        visiting.remove(path)
        visited.add(path)

    walk(origin)
    return [refs[path] for path in sorted(refs, key=str)]


def _binding(scene, view):
    return {"job": scene.reference, "job_id": scene.doc["job_id"],
            "attempt_id": scene.doc["attempt_id"], "view_id": view["id"]}


class RenderJob:
    """Immutable approved input. Export and render receipts are produced separately."""

    def __init__(self, path):
        self.path = Path(path).resolve(strict=True)
        self.doc, sha = _json_file(self.path)
        self.reference = {"path": str(self.path), "sha256": sha}
        self.root = self.path.parent
        self.host = self.doc.get("host")
        if self.doc.get("schema") != JOB or self.host not in FORMATS:
            raise ValueError("Formal job requires supported host and schema")
        ids = (self.doc.get("job_id"), self.doc.get("attempt_id"))
        if not all(isinstance(value, str) and NAME.fullmatch(value) for value in ids):
            raise ValueError("Job lacks stable job_id and attempt_id")
        self.inputs = {field: _ref(self.root, self.doc[field]) for field in ("model", "scene", "audit")}
        if "ledger" in self.doc:
            self.inputs["ledger"] = _ref(self.root, self.doc["ledger"])
        if Path(self.inputs["model"]["path"]).suffix.lower() != FORMATS[self.host]:
            raise ValueError("Job must bind a saved native model")
        self.views = keys(self.doc["views"])
        if not self.views:
            raise ValueError("Formal job lacks views")
        reserved = {self.path, *(Path(ref["path"]) for ref in self.inputs.values())}
        for view_id, view in self.views.items():
            reserved_roles = view.get("artifacts", {})
            if (not isinstance(reserved_roles, dict) or reserved_roles.keys() - {"master", "display"}
                    or any(value is not None for value in reserved_roles.values())):
                raise ValueError("Master and display artifact placeholders must be null on this batch")
            if not NAME.fullmatch(view_id):
                raise ValueError("Invalid view_id: " + view_id)
            adapter = view.get("adapter", "su-standalone" if self.host == "su" else None)
            if adapter not in ADAPTERS[self.host]:
                raise ValueError("Job view does not specify an approved adapter for host: " + view_id)
            view["adapter"] = adapter
            view["camera"] = _job_camera(adapter, view["camera"])
            view["settings"] = _job_settings(adapter, view["settings"])
            if adapter in DIRECT and "dependencies" not in view:
                raise ValueError("Direct host rendering must declare approved dependencies (or empty list)")
            if "dependencies" in view:
                view["dependencies"] = _dependencies(self.root, view["dependencies"])
            for field, ext in (("output", ".png"), ("export_receipt", ".json"), ("render_receipt", ".json")):
                target = _absolute(self.root, view[field])
                if target.suffix.lower() != ext or target in reserved:
                    raise ValueError("Duplicate or invalid view path: " + str(target))
                reserved.add(target)
                view[field] = str(target)
            if "comparisons" in view:
                view["comparisons"] = _comparison_plan(self.root, view["comparisons"], reserved)

    def check_inputs(self):
        for ref in [self.reference, *self.inputs.values()]:
            _check(ref)
        for view in self.views.values():
            for kind, plan in view.get("comparisons", {}).items():
                refs = ([plan["baseline_receipt"], *plan["observations"]] if kind == "hdri_orientation"
                        else [plan["lut"], plan["observation"]])
                for ref in refs:
                    _check(ref)

    def planned_path(self, field, supplied):
        spec = self.inputs.get(field)
        if supplied is not None and (spec is None or Path(supplied).resolve() != Path(spec["path"])):
            raise ValueError("CLI evidence disagrees with approved job: " + field)
        return spec["path"] if spec else None

    def binding(self, view_id):
        if view_id is not None:
            return _binding(self, self.view(view_id))
        return {"job": self.reference, "job_id": self.doc["job_id"], "attempt_id": self.doc["attempt_id"]}

    def view(self, view_id):
        if view_id not in self.views:
            raise ValueError("View not listed in approved job: " + str(view_id))
        return self.views[view_id]

    def export(self, view):
        receipt_path = Path(view["export_receipt"])
        doc, sha = _json_file(receipt_path)
        loc = receipt_path.parent
        if doc.get("schema") != EXPORT or any(doc.get(key) != value for key, value in _binding(self, view).items()):
            raise ValueError("Native export receipt disagrees with current job or view: " + view["id"])
        model = _ref(loc, doc["model"])
        if model != self.inputs["model"]:
            raise ValueError("Native export source model disagrees with preflight revision: " + view["id"])
        _check(model)
        adapter = view["adapter"]
        if not _camera_matches(view, doc["camera"]):
            raise ValueError("Native export camera state disagrees with approved view: " + view["id"])
        if adapter != "su-standalone" and (
            doc.get("adapter") != adapter or not _same_readback(doc.get("settings"), view["settings"])
        ):
            raise ValueError("Native submission receipt adapter or settings disagree with job: " + view["id"])
        export = _ref(loc, doc["export"])
        _check(export)
        deps = _dependencies(loc, doc["dependencies"])
        if adapter in DIRECT:
            if export != model:
                raise ValueError("Direct render input must be the approved native model file")
            actual = deps
        else:
            actual = dependencies_for(export["path"])
            if deps != actual:
                raise ValueError("Actual V-Ray export dependencies disagree with export receipt: " + view["id"])
        if "dependencies" in view and actual != view["dependencies"]:
            raise ValueError("Actual dependencies disagree with approved job: " + view["id"])
        receipt = {"path": str(receipt_path), "sha256": sha}
        _check(receipt)
        _check(export)
        return {"export_receipt": receipt, "export": export, "dependencies": actual}

    def approve(self, view_id, directory, report, evidence):
        view = self.view(view_id)
        if any(Path(view[field]).exists() for field in ("output", "render_receipt")):
            raise ValueError("Current job requires unused output and render_receipt paths")
        self.check_inputs()
        actual = self.export(view)
        for kind, plan in view.get("comparisons", {}).items():
            ref = plan["observations"][1] if kind == "hdri_orientation" else plan["observation"]
            ref, observed = _comparison_observation(self.root, ref, self, view)
            if kind == "hdri_orientation":
                _comparison_environment(observed, ref, actual)
        directory = Path(directory).resolve()
        check_path, approval_path = directory / "render-check.json", directory / "render-approval.json"
        if check_path.exists() or approval_path.exists():
            raise ValueError("Render approval directory already occupied; use a fresh attempt directory")
        write_once(check_path, report)
        approval = {"schema": APPROVAL, **_binding(self, view), **actual,
                    "check": file_ref(check_path), "evidence": evidence,
                    **{field: view[field] for field in ("camera", "settings", "output", "render_receipt")}}
        if view["adapter"] == "su-standalone":
            approval["renderer_modes"] = _su_renderer_modes(view["settings"])
        else:
            approval["adapter"] = view["adapter"]
        write_once(approval_path, approval)
        return file_ref(approval_path)

    def _rendered_view(self, view):
        view_id = view["id"]
        path = Path(view["render_receipt"])
        receipt, sha = _json_file(path)
        if receipt.get("schema") != RECEIPT or any(
            receipt.get(key) != value for key, value in _binding(self, view).items()
        ):
            raise ValueError("Render receipt disagrees with current job or view: " + view_id)
        proof_ref = _ref(path.parent, receipt["approval"])
        proof, proof_sha, source, _ = _load_approval(proof_ref["path"])
        if proof_sha != proof_ref["sha256"] or source.reference != self.reference or proof["view_id"] != view_id:
            raise ValueError("Render receipt references another approval: " + view_id)
        _check(proof_ref)
        _execution(proof, view, receipt)
        _renderer_evidence(proof, view, receipt)
        _check(_ref(path.parent, receipt["log"]))
        image = _ref(path.parent, receipt["output"])
        if image["path"] != view["output"]:
            raise ValueError("Delivered image is not the registered output for view: " + view_id)
        receipt_ref = {"path": str(path), "sha256": sha}
        _check(image)
        _check(receipt_ref)
        return {"image": image, "receipt": receipt_ref}, proof

    def delivery(self, review):
        approved, proofs, seen_exports = {}, {}, set()
        for view_id, view in self.views.items():
            delivered, proof = self._rendered_view(view)
            exported = proof["export"]["path"]
            if view["adapter"] not in DIRECT:
                if exported in seen_exports:
                    raise ValueError("Distinct views shared one native export path: " + view_id)
                seen_exports.add(exported)
            approved[view_id], proofs[view_id] = delivered, proof

        full_views = set()
        for item in review["view_sources"]:
            view = self.view(item["view_id"])
            view_id = view["id"]
            if item["camera"] != view["camera"]["name"] or item["source"] != approved[view_id]["image"]:
                raise ValueError("Visual review references another view or attempt image: " + view_id)
            if item["full"]:
                if view_id in full_views:
                    raise ValueError("Visual review submitted duplicate full-frame image for view: " + view_id)
                full_views.add(view_id)
        if full_views != self.views.keys():
            raise ValueError("Delivery lacks full-frame visual review for views: " + ", ".join(sorted(self.views.keys() - full_views)))
        qa = None
        for view_id, view in self.views.items():
            plans = view.get("comparisons", {})
            if plans:
                if qa is None:
                    qa = _comparison_qa()
                proof = proofs[view_id]
                approved[view_id]["comparisons"] = {
                    kind: _verify_comparison(self, view, proof, approved[view_id], qa, plan)
                    for kind, plan in plans.items()
                }
        return approved


def _comparison_observation(root, reference, job, view):
    ref = _ref(root, reference)
    path = _check(ref)
    actual, sha = _json_file(path)
    if (sha != ref["sha256"] or actual.get("schema") != COMPARISON_NATIVE or actual.get("host") != job.host
            or not isinstance(actual.get("host_version"), str) or not actual["host_version"].strip()
            or _ref(path.parent, actual["model"]) != job.inputs["model"]
            or not _camera_matches(view, actual["camera"])
            or not _same_readback(_job_settings(view["adapter"], actual["settings"]), view["settings"])):
        raise ValueError("Comparison native readback is not bound to current model, camera, and settings")
    return ref, actual


def _comparison_environment(actual, ref, approval):
    environment = actual["environment"]
    if (not isinstance(environment, dict)
            or set(environment) != {"owner", "role", "asset", "fixed", "direction_world"}
            or not all(isinstance(environment[field], str) and environment[field].strip() for field in ("owner", "role"))
            or not isinstance(environment["fixed"], dict) or not environment["fixed"]
            or not SHA.fullmatch(str(actual.get("fixed_scene_sha256", "")))):
        raise ValueError("HDRI comparison lacks binding, fixed parameters, or rotation-excluding scene hash")
    asset = _ref(Path(ref["path"]).parent, environment["asset"])
    if asset not in approval["dependencies"]:
        raise ValueError("HDRI texture is not in approved render dependencies")
    _check(asset)
    return {**environment, "asset": asset}


def _verify_hdri_comparison(job, view, approval, delivered, qa, plan, root, data):
    refs = data["observations"]
    if not isinstance(refs, list) or [_ref(root, ref) for ref in refs] != plan["observations"]:
        raise ValueError("HDRI comparison observations disagree with pre-approval pinned evidence")
    baseline_path = _check(plan["baseline_receipt"])
    receipt, baseline_sha = _json_file(baseline_path)
    baseline_job = RenderJob(_check(_ref(baseline_path.parent, receipt["job"])))
    baseline_view = baseline_job.view(receipt["view_id"])
    previous, previous_approval = baseline_job._rendered_view(baseline_view)
    if (baseline_sha != previous["receipt"]["sha256"] or previous["receipt"] != plan["baseline_receipt"]
            or baseline_job.host != job.host or baseline_view["adapter"] != view["adapter"]
            or baseline_job.inputs["model"]["sha256"] == job.inputs["model"]["sha256"]
            or not _same_readback(baseline_view["camera"], view["camera"])
            or not _same_readback(baseline_view["settings"], view["settings"])
            or previous_approval["dependencies"] != approval["dependencies"]):
        raise ValueError("HDRI comparison renders do not share controlled camera, settings, dependencies, or distinct revisions")
    a_ref, a = _comparison_observation(root, refs[0], baseline_job, baseline_view)
    b_ref, b = _comparison_observation(root, refs[1], job, view)
    a_env = _comparison_environment(a, a_ref, previous_approval)
    b_env = _comparison_environment(b, b_ref, approval)
    before, after = a_env.pop("direction_world"), b_env.pop("direction_world")
    if (a["host_version"] != b["host_version"] or a["fixed_scene_sha256"] != b["fixed_scene_sha256"]
            or a_env != b_env or previous["image"]["path"] == delivered["image"]["path"]):
        raise ValueError("HDRI comparison altered native state beyond orientation")
    delta = qa.hdri_yaw(before, after, plan["delta_deg"])
    changed = qa.verify_hdri_frames(previous["image"]["path"], delivered["image"]["path"])
    for ref in (a_ref, b_ref, previous["receipt"], previous["image"], delivered["image"], a_env["asset"]):
        _check(ref)
    return {"baseline_receipt": previous["receipt"], "baseline": previous["image"], "current": delivered["image"],
            "observations": [a_ref, b_ref], "asset": a_env["asset"], "yaw_delta_deg": delta, "changed_pixels": changed}


def _verify_lut_comparison(job, view, delivered, qa, plan, root, data):
    base, graded = (_ref(root, data[field]) for field in ("base", "graded"))
    if base != delivered["image"] or graded["path"] == base["path"]:
        raise ValueError("Same-frame LUT must use the exact base image path and hash from current render receipt")
    if _ref(root, data["observation"]) != plan["observation"]:
        raise ValueError("Same-frame LUT native readback disagrees with pre-approval evidence")
    native_ref, observation = _comparison_observation(root, data["observation"], job, view)
    display = observation["display"]
    if (not isinstance(display, dict) or set(display) != {"device", "view_transform", "look", "exposure", "gamma", "applications"}
            or display["device"] != "sRGB" or type(display["applications"]) is not int or display["applications"] != 1
            or not all(isinstance(display[key], str) and display[key].strip() for key in ("view_transform", "look"))
            or not num(display["exposure"]) or not num(display["gamma"]) or display["gamma"] <= 0):
        raise ValueError("Same-frame LUT lacks valid readback of single display-referred sRGB chain")
    native = view["settings"].get("native", {})
    if any(key in native and not _same_readback(native[key], display[key])
           for key in ("view_transform", "look", "exposure", "gamma")):
        raise ValueError("Same-frame LUT display chain disagrees with approved formal render")
    metrics = qa.verify_same_frame_lut(_check(base), _check(graded), _check(plan["lut"]))
    for ref in (base, graded, plan["lut"], native_ref, delivered["receipt"]):
        _check(ref)
    return {"base": base, "graded": graded, "lut": plan["lut"], "observation": native_ref, **metrics}


def _verify_comparison(job, view, approval, delivered, qa, plan):
    path = Path(plan["proof_path"])
    data, sha = _json_file(path)
    kind = plan["kind"]
    expected = {"observations"} if kind == "hdri_orientation" else {"base", "graded", "observation"}
    if data.get("schema") != COMPARISON or data.get("kind") != kind or set(data) != expected | {"schema", "kind"}:
        raise ValueError("Per-view comparison proof disagrees with approved kind")
    if kind == "hdri_orientation":
        result = _verify_hdri_comparison(job, view, approval, delivered, qa, plan, path.parent, data)
    else:
        result = _verify_lut_comparison(job, view, delivered, qa, plan, path.parent, data)
    proof = {"path": str(path), "sha256": sha}
    _check(proof)
    return {"proof": proof, **result}


def _dependencies(root, refs):
    if not isinstance(refs, list):
        raise ValueError("Missing native dependency list")
    checked = [_ref(root, item) for item in refs]
    if len({item["path"] for item in checked}) != len(checked):
        raise ValueError("Dependency list contains duplicate files")
    for item in checked:
        _check(item)
    return sorted(checked, key=lambda item: item["path"])


def _observe(job, view, observed):
    model = _ref(job.root, observed["model"])
    if model != job.inputs["model"] or not _camera_matches(view, observed["camera"]):
        raise ValueError("Native readback disagrees with approved source model or camera")
    _check(model)
    adapter = view["adapter"]
    result = {"model": model, "camera": _job_camera(adapter, observed["camera"])}
    if adapter != "su-standalone":
        settings = _job_settings(adapter, observed["settings"])
        if not _same_readback(settings, view["settings"]):
            raise ValueError("Native effective render settings disagree with job")
        result.update(adapter=adapter, settings=settings)
    return result


def record_export(job_path, view_id, filename, observed):
    job = RenderJob(job_path)
    job.check_inputs()
    view = job.view(view_id)
    if view["adapter"] in DIRECT:
        raise ValueError("Direct native render requires prepare_native receipt")
    native = _observe(job, view, observed)
    export = file_ref(filename)
    if export["path"] in {view["output"], view["export_receipt"], view["render_receipt"]}:
        raise ValueError("Native export path collides with job output path")
    deps = dependencies_for(export["path"])
    if "dependencies" in view and deps != view["dependencies"]:
        raise ValueError("Actual export dependencies disagree with approved job")
    _check(export)
    job.check_inputs()
    write_once(view["export_receipt"], {"schema": EXPORT, **_binding(job, view), **native,
                                       "export": export, "dependencies": deps})
    return file_ref(view["export_receipt"])


def prepare_native(job_path, view_id, observed):
    job = RenderJob(job_path)
    job.check_inputs()
    view = job.view(view_id)
    if view["adapter"] not in DIRECT:
        raise ValueError("This view adapter requires an actual native export file")
    native = _observe(job, view, observed)
    deps = _dependencies(job.root, observed["dependencies"])
    if deps != view["dependencies"]:
        raise ValueError("Native dependency readback disagrees with approved job")
    write_once(view["export_receipt"], {"schema": EXPORT, **_binding(job, view), **native,
                                       "export": native["model"], "dependencies": deps})
    return file_ref(view["export_receipt"])


def gate_approval(job_path, view_id, directory):
    from preflight import main as preflight_main
    path = Path(directory).resolve() / "render-approval.json"
    args = ["gate", "--stage", "render", "--job", str(job_path),
            "--view", view_id, "--out", str(path.parent)]
    if preflight_main(args) != 0:
        raise ValueError(f"Shared render gate blocked; inspect {path.parent / 'model-check.json'}")
    return path, load_approval(path)


def load_approval(path):
    return _load_approval(path)[0]


def render_stage(output):
    target = Path(output).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"Output target already occupied: {target}")
    return Path(tempfile.mkdtemp(prefix=".dcc-render-", dir=target.parent)) / target.name


def _load_approval(path):
    path = Path(path).resolve(strict=True)
    approval, sha = _json_file(path)
    job = RenderJob(approval["job"]["path"])
    job.check_inputs()
    view = job.view(approval["view_id"])
    if approval.get("schema") != APPROVAL or any(
        approval.get(key) != value for key, value in _binding(job, view).items()
    ):
        raise ValueError("Render approval disagrees with job manifest")
    if approval.get("adapter", "su-standalone") != view["adapter"]:
        raise ValueError("Approved render adapter disagrees with job")
    for field in ("camera", "settings", "output", "render_receipt"):
        if approval.get(field) != view[field]:
            raise ValueError("Submission disagrees with job input: " + field)
    if view["adapter"] == "su-standalone" and (
        "renderer_modes" in approval or "cuda_device_mode" in view["settings"]
    ):
        if approval.get("renderer_modes") != _su_renderer_modes(view["settings"]):
            raise ValueError("Approved renderer mode requirement disagrees with job")
    if any(approval.get(key) != value for key, value in job.export(view).items()):
        raise ValueError("Submitted export or dependencies disagree with approval")
    check_path = _check(_ref(path.parent, approval["check"]))
    report, _ = _json_file(check_path)
    if (report.get("allowed") is not True or report.get("stage") != "render"
            or report.get("render_job") != _binding(job, view)
            or report.get("model_sha256") != job.inputs["model"]["sha256"]
            or report.get("scene_sha256") != job.inputs["scene"]["sha256"]
            or report.get("audit_sha256") != job.inputs["audit"]["sha256"]):
        raise ValueError("Render approval is not tied to passing preflight for current round")
    for value in approval["evidence"]:
        _check(_ref(path.parent, value))
    _check({"path": str(path), "sha256": sha})
    return approval, sha, job, view


def _standalone_arguments(argv):
    if not isinstance(argv, list) or not all(isinstance(arg, str) and "=" in arg for arg in argv):
        raise ValueError("Missing V-Ray command arguments")
    actual = dict(arg.split("=", 1) for arg in argv)
    if len(actual) != len(argv):
        raise ValueError("Duplicate V-Ray command arguments")
    for flag in ("-sceneFile", "-imgFile"):
        if flag in actual:
            path = Path(actual[flag])
            if not path.is_absolute():
                raise ValueError("V-Ray scene and staged image must use absolute paths")
            actual[flag] = str(path.resolve())
    return actual


def _argv(approval, argv):
    actual = _standalone_arguments(argv)
    settings = approval["settings"]
    expected = {"-sceneFile": approval["export"]["path"], "-display": "0", "-region": "none",
                "-autoClose": "1", "-verboseLevel": "3", "-imgWidth": str(settings["width"]),
                "-imgHeight": str(settings["height"]), "-rtEngine": ENGINE[settings["engine"]]}
    for key, flag in (("max_time", "-rtTimeOut"), ("noise", "-rtNoise")):
        if key in settings:
            try:
                if float(actual.pop(flag)) != settings[key]:
                    raise ValueError()
            except (ValueError, KeyError) as exc:
                raise ValueError("Actual V-Ray argument disagrees with approved value: " + flag) from exc
    result = Path(actual.pop("-imgFile", ""))
    target = Path(approval["output"])
    if (actual != expected or result.name != target.name or result.parent.parent != target.parent
            or not result.parent.name.startswith(".su-vray-")):
        raise ValueError("Actual V-Ray arguments, export file, or staging location disagree with approved job")


def _stage_path(approval, value):
    path = Path(value).resolve()
    output = Path(approval["output"])
    if path.name != output.name or path.parent.parent != output.parent or not path.parent.name.startswith(".dcc-render-"):
        raise ValueError("Renderer did not use controlled staging path for current round")
    return path


def _execution(approval, view, run):
    adapter = view["adapter"]
    if adapter == "su-standalone":
        _argv(approval, run["argv"])
        return {"argv": run["argv"]}
    stage = _stage_path(approval, run["staged_image"])
    if adapter == "max-standalone":
        settings = approval["settings"]
        expected = {"-sceneFile": approval["export"]["path"], "-imgFile": str(stage),
                    "-imgWidth": str(settings["width"]), "-imgHeight": str(settings["height"]),
                    "-region": "none", "-display": "0", "-numThreads": str(settings["threads"]),
                    "-autoClose": "1", "-rtEngine": ENGINE["cpu"]}
        argv = run["argv"]
        if _standalone_arguments(argv) != expected:
            raise ValueError("Actual Max Standalone arguments or export file disagree with approved job")
        return {"argv": argv, "staged_image": str(stage)}
    if not isinstance(run["native"], dict):
        raise ValueError("Missing host actual readback at submission")
    observed = run["native"]
    model = _ref(Path(approval["job"]["path"]).parent, observed["model"])
    if model != approval["export"] or not _camera_matches(view, observed["camera"]):
        raise ValueError("Submitted host model or camera disagrees with approved job")
    if not _same_readback(observed["settings"], view["settings"]):
        raise ValueError("Submitted host render settings disagree with approved job")
    if _dependencies(Path(approval["job"]["path"]).parent, observed["dependencies"]) != approval["dependencies"]:
        raise ValueError("Submitted host dependencies disagree with approved job")
    return {"native": observed, "staged_image": str(stage)}


def _renderer_evidence(approval, view, run):
    if view["adapter"] != "su-standalone":
        return {}
    if "renderer_modes" not in approval and "renderer" not in run:
        return {}  # Approvals created before this check can still be used to review their receipts.
    renderer = run.get("renderer")
    if (not isinstance(renderer, dict) or renderer.get("matches_expected") is not True
            or renderer.get("mode") not in _su_renderer_modes(view["settings"])):
        raise ValueError("V-Ray actual engine or device disagrees with approval, or valid log readback is missing")
    return {"renderer": renderer}


def verify_submission(path, run):
    """Check the actual host or Standalone arguments before the render side effect."""
    approval, _, _, view = _load_approval(path)
    _execution(approval, view, run)
    if any(Path(view[field]).exists() for field in ("output", "render_receipt")):
        raise FileExistsError("Current round output or render receipt already exists")
    return approval


def _verify_png(path, settings):
    size = (settings["width"], settings["height"])
    try:
        from PIL import Image
    except ImportError:
        if not PNG_PYTHON.is_file():
            raise ValueError("Current host lacks PNG decoding runtime")
        source = ("import sys; from PIL import Image; "
                  "im=Image.open(sys.argv[1]); im.load(); "
                  "sys.exit(0 if im.format=='PNG' and im.size==tuple(map(int,sys.argv[2:])) else 2)")
        result = subprocess.run([str(PNG_PYTHON), "-B", "-X", "utf8", "-c", source, str(path), *map(str, size)],
                                capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise ValueError("Formal image dimensions or format disagree with approved job")
    else:
        with Image.open(path) as image:
            if image.format != "PNG" or image.size != size:
                raise ValueError("Formal image dimensions or format disagree with approved job")
            image.load()


def finish(path, run):
    approval, sha, job, view = _load_approval(path)
    evidence = _execution(approval, view, run)
    evidence.update(_renderer_evidence(approval, view, run))
    log = _ref(Path(path).resolve().parent, run["log"])
    _check(log)
    if view["adapter"] == "su-standalone" and Path(log["path"]).parent != Path(path).resolve().parent:
        raise ValueError("V-Ray log is not inside current approval directory")
    image = file_ref(evidence.get("staged_image", view["output"]))
    if image["sha256"] != run["image_sha256"]:
        raise ValueError("Formal image SHA-256 disagrees with rendered output")
    _verify_png(image["path"], view["settings"])
    _check(image)
    if "staged_image" in evidence:
        if Path(view["render_receipt"]).exists():
            raise FileExistsError("Current round render receipt already exists")
        os.link(image["path"], view["output"])
        image = {"path": view["output"], "sha256": image["sha256"]}
        _check(image)
    write_once(view["render_receipt"], {"schema": RECEIPT, **_binding(job, view), **evidence,
                                       "approval": {"path": str(Path(path).resolve()), "sha256": sha},
                                       "log": log, "output": image})
    if "staged_image" in evidence:
        stage = Path(evidence["staged_image"])
        try:
            stage.unlink(missing_ok=True)
            stage.parent.rmdir()
        except OSError:
            pass  # Keep renderer siblings and ignore a cleanup failure after publication.
    return file_ref(view["render_receipt"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    export = commands.add_parser("record-export")
    for field in ("job", "view", "export"):
        export.add_argument("--" + field, required=True)
    receipt = commands.add_parser("finish")
    receipt.add_argument("--approval", required=True)
    args = parser.parse_args()
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        outcome = (record_export(args.job, args.view, args.export, data) if args.action == "record-export"
                   else finish(args.approval, data))
        print(json.dumps(outcome, ensure_ascii=True))
        return 0
    except (OSError, ValueError, TypeError, KeyError, IndexError, ImportError, RecursionError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
