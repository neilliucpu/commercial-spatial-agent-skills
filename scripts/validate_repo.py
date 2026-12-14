#!/usr/bin/env python3
"""Repository integrity validator for commercial-spatial-agent-skills."""

from __future__ import annotations

import json
from collections import Counter
import re
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = REPO_ROOT / "skills"
CATALOG_PATH = REPO_ROOT / "skills-catalog.json"

CJK_RE = re.compile(r"[\u4e00-\u9fff]")

FORBIDDEN_PATTERNS = [
    ("local_path", re.compile(r"(?i)(?<![\w])(?:[a-z]:[\\/]|/(?:home|Users)/[^\s/]+/)")),
    ("email", re.compile(r"(?i)[\w.+-]+@[\w-]+(?:\.[a-z0-9-]+)+\b")),
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    ("token", re.compile(r"\b(?:gh[pousr]_|github_pat_|sk-|AKIA)[A-Za-z0-9_-]{16,}")),
    ("credential_url", re.compile(r"https?://[^\s/]+:[^\s/]+@")),
    ("local_dependency", re.compile(r"\bagent-(?:tools|knowledge|bridge)\b")),
]
DEMO_IMAGES = {"examples/visual-gate-demo/ab-compare.jpg", "examples/visual-gate-demo/candidate-marked.png"}


def check_links(path: Path, content: str) -> list[str]:
    errors = []
    for ref in re.findall(r"\]\(([^)\s#]+)", content):
        if ref.startswith(("https://", "http://", "mailto:")):
            continue
        target = (path.parent / ref).resolve()
        if not target.is_relative_to(REPO_ROOT) or not target.exists():
            errors.append(f"Invalid local link in {path.relative_to(REPO_ROOT)}: {ref}")
    return errors


TEXT_EXTENSIONS = {
    ".md", ".py", ".ps1", ".rb", ".ms", ".js", ".mjs",
    ".json", ".yaml", ".yml", ".txt", ".gitignore",
}


def parse_frontmatter(text: str) -> tuple[dict[str, str], str] | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None
    meta: dict[str, str] = {}
    for line in lines[1:end_idx]:
        if ":" in line and not line.startswith(" ") and not line.startswith("-"):
            key, val = line.split(":", 1)
            meta[key.strip()] = val.strip().strip('"').strip("'")
    return meta, "\n".join(lines[end_idx + 1 :])


def validate_repo() -> int:
    errors: list[str] = []

    if not CATALOG_PATH.is_file():
        print("ERROR: Missing skills-catalog.json", file=sys.stderr)
        return 1

    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    catalog_names = [s["name"] for s in catalog.get("skills", [])]
    actual_dirs = sorted(p.name for p in SKILLS_DIR.iterdir() if p.is_dir()) if SKILLS_DIR.is_dir() else []

    if sorted(catalog_names) != actual_dirs:
        errors.append(f"Catalog mismatch: catalog={sorted(catalog_names)} actual={actual_dirs}")

    groups = catalog.get("groups", {})
    members = [name for group in groups.values() for name in group["skills"]]
    if not actual_dirs or Counter(members) != Counter(catalog_names):
        errors.append("Each catalog entry must appear in exactly one group")
    for item in catalog["skills"]:
        if item["name"] not in groups.get(item.get("group"), {}).get("skills", []):
            errors.append(f"Incorrect group for {item['name']}")

    for skill_name in actual_dirs:
        skill_md = SKILLS_DIR / skill_name / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"Missing SKILL.md in skills/{skill_name}")
            continue
        parsed = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
        if parsed is None:
            errors.append(f"Invalid or missing YAML frontmatter in skills/{skill_name}/SKILL.md")
            continue
        meta, body = parsed
        if meta.get("name") != skill_name:
            errors.append(f"Frontmatter name '{meta.get('name')}' != directory '{skill_name}'")
        if not meta.get("description"):
            errors.append(f"Empty frontmatter description in skills/{skill_name}/SKILL.md")
        if not body.strip():
            errors.append(f"Empty SKILL.md body in skills/{skill_name}/SKILL.md")

    py_count = 0
    json_count = 0
    text_count = 0

    for path in sorted(REPO_ROOT.rglob("*")):
        rel = path.relative_to(REPO_ROOT)
        if ".git" in rel.parts:
            continue
        if path.is_symlink() or path.resolve() != path:
            errors.append(f"Linked path: {rel}")
            continue
        if path.name == "__pycache__" or path.suffix in {".pyc", ".pyo"}:
            errors.append(f"Forbidden compiled artifact: {rel}")
            continue
        if not path.is_file():
            continue

        if rel.as_posix() in DEMO_IMAGES:
            continue
        if path.name.startswith(".env") or (path.suffix not in TEXT_EXTENSIONS and path.name not in {"LICENSE", ".gitignore", ".gitattributes"}):
            errors.append(f"Unexpected release file: {rel}")
            continue
        text_count += 1
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"UTF-8 decode error in {rel}: {exc}")
            continue

        if path.suffix == ".md":
            errors.extend(check_links(path, content))
        for lineno, line in enumerate(content.splitlines(), 1):
            if CJK_RE.search(line):
                errors.append(f"Chinese character detected in {rel}:{lineno}")
                break
            for label, pat in FORBIDDEN_PATTERNS:
                if pat.search(line):
                    errors.append(f"Forbidden pattern ({label}) in {rel}:{lineno}")
                    break

        if path.suffix == ".json":
            json_count += 1
            try:
                json.loads(content)
            except json.JSONDecodeError as exc:
                errors.append(f"Invalid JSON in {rel}: {exc}")

        if path.suffix == ".py":
            py_count += 1
            try:
                compile(content, str(rel), "exec")
            except SyntaxError as exc:
                errors.append(f"Python syntax error in {rel}: {exc}")

    if errors:
        print(f"VALIDATION FAILED ({len(errors)} issue(s)):", file=sys.stderr)
        for err in errors[:50]:
            print(f"  - {err}", file=sys.stderr)
        if len(errors) > 50:
            print(f"  ... and {len(errors) - 50} more.", file=sys.stderr)
        return 1

    print(
        f"VALIDATION PASSED: {len(actual_dirs)} skills, {text_count} text files, "
        f"{py_count} Python files compiled, {json_count} JSON files valid, "
        "0 CJK characters, no matches for configured privacy patterns."
    )
    return 0


if __name__ == "__main__":
    sys.exit(validate_repo())
