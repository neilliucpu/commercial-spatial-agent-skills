"""Measure independent corresponding rectangles in two display-referred RGB images."""

import argparse
import json
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms


def read_srgb(path):
    with Image.open(path) as image:
        if image.mode not in {"RGB", "RGBA"}:
            raise ValueError(f"{path}: export an 8-bit RGB display image first")
        if image.mode == "RGBA" and image.getchannel("A").getextrema() != (255, 255):
            raise ValueError(f"{path}: composite both images onto their intended background first")
        rgb = image.convert("RGB")
        profile = image.info.get("icc_profile")
        if profile:
            rgb = ImageCms.profileToProfile(rgb, ImageCms.ImageCmsProfile(BytesIO(profile)),
                                            ImageCms.createProfile("sRGB"), outputMode="RGB")
        elif "gamma" in image.info and "srgb" not in image.info and abs(image.info["gamma"] - .45455) > .02:
            raise ValueError(f"{path}: export with a known sRGB transform or an ICC profile")
        return np.asarray(rgb), "ICC to sRGB" if profile else "display sRGB assumed"


def sample(image, box):
    if len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
        raise ValueError(f"Expected a normalized x0,y0,x1,y1 rectangle, got {box}")
    height, width = image.shape[:2]
    x0, y0, x1, y1 = np.rint(np.array(box) * [width, height, width, height]).astype(int)
    pixels = image[y0:y1, x0:x1].reshape(-1, 3)
    if not len(pixels):
        raise ValueError(f"Rectangle is empty after rounding: {box}")
    rgb = pixels.astype(np.float64) / 255
    lin = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    xyz = lin @ np.array([[.4124564, .3575761, .1804375], [.2126729, .7151522, .0721750],
                         [.0193339, .1191920, .9503041]]).T
    xyz_norm = xyz / [.95047, 1, 1.08883]
    d = 6 / 29
    x, y, z = np.where(xyz_norm > d**3, np.cbrt(xyz_norm), xyz_norm / (3*d*d) + 4/29).T
    low, med, high = np.percentile(xyz[:, 1], [10, 50, 90])
    return dict(n=len(rgb), rect_px=[int(i) for i in (x0, y0, x1, y1)], Y=med, Y10=low, Y90=high,
                L=np.median(116*y-16), a=np.median(500*(x-y)), b=np.median(200*(y-z)),
                clipped_white=np.mean((pixels == 255).all(axis=1)))


def compare_profiles(measured, profiles):
    """Compare adjacent median CIELAB L* differences at caller-matched surfaces."""
    if not isinstance(profiles, dict):
        raise ValueError("profiles must be an object keyed by profile name")
    output = {}
    for name, profile in profiles.items():
        if not isinstance(profile, dict):
            raise ValueError(f"Invalid profile: {name}")
        names = profile.get("regions")
        tolerance = profile.get("tolerance_L")
        if not isinstance(names, list) or len(names) < 2 or not all(isinstance(n, str) for n in names):
            raise ValueError(f"{name}: list at least two region names in spatial order")
        if len(set(names)) != len(names) or not set(names) <= measured["reference"]["regions"].keys():
            raise ValueError(f"{name}: expected distinct names from regions")
        if type(tolerance) not in (int, float) or not 0 <= tolerance < float("inf"):
            raise ValueError(f"{name}: specify a finite non-negative tolerance_L in CIELAB L* units")
        steps = []
        for start, end in zip(names, names[1:]):
            step = {"from": start, "to": end}
            for role in ("reference", "render"):
                regions = measured[role]["regions"]
                if regions[start]["rect_px"] == regions[end]["rect_px"]:
                    raise ValueError(f"{name}: {start} and {end} resolve to the same {role} pixels")
                step[f"{role}_delta_L"] = regions[end]["L"] - regions[start]["L"]
            ref, ren = step["reference_delta_L"], step["render_delta_L"]
            if min(abs(ref), abs(ren)) <= tolerance:
                step["comparison"] = "unresolved"
            elif (ref > 0) == (ren > 0):
                step["comparison"] = "same_direction"
            else:
                step["comparison"] = "opposite_direction"
            steps.append(step)
        output[name] = {"tolerance_L": tolerance, "steps": steps}
    return output


def measure(reference, render, spec):
    result = {}
    for role, path in (("reference", reference), ("render", render)):
        img, encoding = read_srgb(path)
        areas = {name: sample(img, boxes[role]) for name, boxes in spec["regions"].items()}
        ratios = {}
        for name, (bright, dark) in spec.get("ratios", {}).items():
            denominator = areas[dark]["Y"]
            ratios[name] = areas[bright]["Y"] / denominator if denominator > 0 else None
        result[role] = {"image": str(path), "encoding": encoding, "regions": areas, "ratios": ratios}
    if "profiles" in spec:
        result["profiles"] = compare_profiles(result, spec["profiles"])
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("reference", "render", "regions", "output"):
        p.add_argument(key, type=Path)
    args = p.parse_args()
    spec = json.loads(args.regions.read_text(encoding="utf-8-sig"))
    result = measure(args.reference, args.render, spec)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
