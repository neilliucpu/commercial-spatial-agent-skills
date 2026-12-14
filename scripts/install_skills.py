#!/usr/bin/env python3
"""Cross-platform installer for commercial-spatial-agent-skills."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = REPO_ROOT / "skills-catalog.json"
SKILLS_DIR = REPO_ROOT / "skills"


def load_catalog() -> dict:
    with CATALOG_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def resolve_skills(catalog: dict, group: str, names: list[str] | None) -> list[str]:
    if names:
        known = {item["name"] for item in catalog["skills"]}
        unknown = [n for n in names if n not in known]
        if unknown:
            raise SystemExit(f"Unknown skill(s): {', '.join(unknown)}")
        return names
    if group == "all":
        return [item["name"] for item in catalog["skills"]]
    groups = catalog.get("groups", {})
    if group not in groups:
        raise SystemExit(f"Unknown group '{group}'. Choose from: all, {', '.join(groups)}")
    return list(groups[group]["skills"])


def default_target(agent: str) -> Path:
    home = Path.home()
    if agent == "codex":
        return home / ".codex" / "skills"
    if agent == "antigravity":
        return home / ".gemini" / "antigravity" / "skills"
    if agent == "claude":
        return home / ".claude" / "skills"
    return home / "agent-skills"


def install_skills(skill_names: list[str], target_dir: Path, force: bool, dry_run: bool) -> int:
    target_dir = target_dir.resolve()
    if target_dir.is_relative_to(REPO_ROOT):
        raise SystemExit("Choose a target outside the repository.")
    pending = []
    for name in dict.fromkeys(skill_names):
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise SystemExit(f"Invalid skill name: {name!r}")
        src, dst = SKILLS_DIR / name, target_dir / name
        if not (src / "SKILL.md").is_file() or src.resolve() != src:
            raise SystemExit(f"Missing or linked skill: {src}")
        if dst.is_symlink() or dst.resolve() != dst:
            if force:
                raise SystemExit(f"Refusing to replace a linked destination: {dst}")
            print(f"[{'dry-run' if dry_run else 'skip'}] skip-linked: {name} -> {dst}")
            continue
        if dst.exists() and not dst.is_dir():
            raise SystemExit(f"Refusing non-directory destination: {dst}")
        if REPO_ROOT.is_relative_to(dst):
            raise SystemExit(f"Destination contains this repository: {dst}")
        exists = dst.exists()
        action = ("backup-and-replace" if force else "skip-exists") if exists else "install"
        if dry_run:
            print(f"[dry-run] {action}: {name} -> {dst}")
        elif exists and not force:
            print(f"[skip] {name} already exists at {dst}")
        else:
            if any(p.is_symlink() or p.resolve() != p for p in src.rglob("*")):
                raise SystemExit(f"Refusing links inside {src}")
            pending.append((src, dst, exists))
    if not pending:
        return 0

    target_dir.mkdir(parents=True, exist_ok=True)
    # Stage every copy on the destination filesystem before replacing any skill.
    stage = Path(tempfile.mkdtemp(prefix=".skill-stage-", dir=target_dir))
    backup = None
    installed, saved = [], []
    try:
        for src, dst, exists in pending:
            shutil.copytree(src, stage / dst.name, ignore=shutil.ignore_patterns("__pycache__", "*.py[co]"))
        for src, dst, exists in pending:
            if dst.is_symlink() or dst.resolve() != dst or dst.is_dir() != exists or (not exists and dst.exists()):
                raise OSError(f"Destination changed during installation: {dst}")
            if exists:
                if backup is None:
                    backup = Path(tempfile.mkdtemp(prefix=".skill-backup-", dir=target_dir))
                    print(f"[backup] {backup}")
                dst.rename(backup / dst.name)
                saved.append(dst)
            (stage / dst.name).rename(dst)
            installed.append(dst)
    except BaseException:
        # Preserve the recovery directory if a locked file prevents rollback.
        for dst in reversed(installed):
            dst.rename(stage / dst.name)
        for dst in reversed(saved):
            (backup / dst.name).rename(dst)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    for dst in installed:
        print(f"[installed] {dst.name} -> {dst}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Install commercial-spatial-agent-skills into an agent skills directory.")
    parser.add_argument("--group", default="all", choices=["all", "core", "cad", "su-vray"], help="Skill group to install (default: all).")
    parser.add_argument("--skills", nargs="+", help="Optional explicit list of skill names to install.")
    parser.add_argument("--agent", default="codex", choices=["codex", "antigravity", "claude", "generic"], help="Target agent preset path when --target is omitted.")
    parser.add_argument("--target", type=Path, help="Explicit target directory for installed skills.")
    parser.add_argument("--force", action="store_true", help="Back up and replace existing directories.")
    parser.add_argument("--dry-run", action="store_true", help="Preview installation actions without writing files.")
    args = parser.parse_args()

    catalog = load_catalog()
    selected = resolve_skills(catalog, args.group, args.skills)
    target = args.target.expanduser().resolve() if args.target else default_target(args.agent)
    print(f"Selected {len(selected)} skill(s); target directory: {target}")
    return install_skills(selected, target, args.force, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
