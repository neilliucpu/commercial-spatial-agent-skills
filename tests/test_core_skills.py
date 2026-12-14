"""Unit tests for Core Agent Infrastructure skills and installer."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
TASK_SCRIPTS = REPO_ROOT / "skills" / "task-and-visual-verification" / "scripts"
INSTALLER_PATH = REPO_ROOT / "scripts" / "install_skills.py"

if str(TASK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(TASK_SCRIPTS))

import task_guard  # noqa: E402
import visual_gate  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def _load_installer():
    spec = importlib.util.spec_from_file_location("install_skills", INSTALLER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TestTaskGuard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_status_detects_protected_drift(self) -> None:
        protected_file = self.root / "camera.json"
        protected_file.write_text('{"fov": 35}\n', encoding="utf-8")
        ledger_path = _write_json(
            self.root / "ledger.json",
            {
                "task": "camera-lock",
                "operator": "op-1",
                "reviewer": "rev-1",
                "protected": [{"path": "camera.json", "sha256": _sha256(protected_file)}],
                "requirements": [
                    {"id": "R1", "source": "user brief", "acceptance": "fov stays 35mm"}
                ],
            },
        )
        ok_payload, ok_code = task_guard.cmd_status(ledger_path)
        self.assertEqual(ok_code, 0)
        self.assertEqual(ok_payload["status"], "ok")
        self.assertEqual(ok_payload["protected_drift"], [])

        protected_file.write_text('{"fov": 24}\n', encoding="utf-8")
        drift_payload, drift_code = task_guard.cmd_status(ledger_path)
        self.assertEqual(drift_code, 1)
        self.assertEqual(drift_payload["status"], "drift-detected")
        self.assertEqual(len(drift_payload["protected_drift"]), 1)

    def test_propose_blocks_banned_hypothesis_unless_overridden(self) -> None:
        old_ev = self.root / "old_ev.txt"
        old_ev.write_text("run1 failed\n", encoding="utf-8")
        new_ev = self.root / "new_ev.txt"
        new_ev.write_text("run2 measured 18% gain\n", encoding="utf-8")
        ledger_path = _write_json(
            self.root / "ledger.json",
            {
                "task": "lighting-fix",
                "banned_hypotheses": [
                    {
                        "id": "H1",
                        "signature": "increase cove intensity without baffle check",
                        "tested_evidence_sha256": _sha256(old_ev),
                    }
                ],
            },
        )
        blocked, code = task_guard.cmd_propose(
            ledger_path, "H2", "increase cove intensity without baffle check", None
        )
        self.assertEqual(code, 1)
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["reason"], "repeat_dead_end")

        allowed, code2 = task_guard.cmd_propose(
            ledger_path,
            "H2",
            "increase cove intensity without baffle check",
            "Measured baffle offset=12mm in section_a.png",
            new_ev,
        )
        self.assertEqual(code2, 0)
        self.assertEqual(allowed["status"], "allowed_with_override")

    def test_snapshot_frozen_keys_and_rollback(self) -> None:
        state_dir = self.root / "snap_state"
        approved = _write_json(
            self.root / "approved.json", {"camera": {"fov": 35}, "exposure": 0.0}
        )
        init_args = argparse.Namespace(
            snap_action="init",
            root=state_dir,
            files=[str(approved)],
            stage="lighting",
            next_stage=None,
            max_vars=1,
            frozen_keys="camera",
            verdict="ROLLBACK",
            verify_receipt=None,
            ledger=None,
            review=None,
            diff_signature=None,
            note="",
        )
        res_init, code_init = task_guard.cmd_snapshot(init_args)
        self.assertEqual(code_init, 0)
        self.assertEqual(res_init["status"], "initialised")

        bad_cand = _write_json(
            self.root / "bad_cand.json", {"camera": {"fov": 28}, "exposure": 0.0}
        )
        propose_bad = argparse.Namespace(**{**vars(init_args), "snap_action": "propose", "files": [str(bad_cand)]})
        res_bad, code_bad = task_guard.cmd_snapshot(propose_bad)
        self.assertEqual(code_bad, 1)
        self.assertEqual(res_bad["status"], "hold")
        self.assertTrue(any("Frozen key" in v for v in res_bad["violations"]))

        good_cand = _write_json(
            self.root / "good_cand.json", {"camera": {"fov": 35}, "exposure": 0.5}
        )
        propose_good = argparse.Namespace(**{**vars(init_args), "snap_action": "propose", "files": [str(good_cand)]})
        res_good, code_good = task_guard.cmd_snapshot(propose_good)
        self.assertEqual(code_good, 0)
        self.assertEqual(res_good["status"], "allowed")

        rb_args = argparse.Namespace(
            **{
                **vars(init_args),
                "snap_action": "commit",
                "files": [str(good_cand)],
                "verdict": "ROLLBACK",
                "note": "too bright in ceiling cove",
            }
        )
        res_rb, code_rb = task_guard.cmd_snapshot(rb_args)
        self.assertEqual(code_rb, 0)
        self.assertEqual(res_rb["status"], "ROLLBACK")

        res_repeat, code_repeat = task_guard.cmd_snapshot(propose_good)
        self.assertEqual(code_repeat, 1)
        self.assertTrue(any("Repeat of previously rejected" in v for v in res_repeat["violations"]))

    def test_verify_rejects_boilerplate_and_passes_concrete_review(self) -> None:
        base_img = self.root / "baseline.png"
        cand_img = self.root / "candidate.png"
        Image.new("RGB", (64, 64), (80, 80, 80)).save(base_img)
        Image.new("RGB", (64, 64), (120, 120, 120)).save(cand_img)

        ledger_path = _write_json(
            self.root / "ledger.json",
            {
                "task": "render-pass",
                "operator": "op-a",
                "reviewer": "rev-b",
                "review_mode": "dual_agent",
                "active_run_id": "R2",
                "active_baseline": {"path": "baseline.png", "sha256": _sha256(base_img)},
                "forbidden": [{"id": "F1", "rule": "Preserve camera focal length"}],
                "requirements": [
                    {
                        "id": "REQ-1",
                        "source": "user request",
                        "acceptance": "lift wall exposure without clipping",
                        "expects_change": True,
                    }
                ],
            },
        )
        ledger_sha = _sha256(ledger_path)

        bad_review = _write_json(
            self.root / "bad_review.json",
            {
                "reviewer": "rev-b",
                "ledger_sha256": ledger_sha,
                "source_checked": True,
                "unlisted": [],
                "forbidden_checks": {"F1": {"violated": False, "evidence": "camera.json hash unchanged in R2"}},
                "items": {
                    "REQ-1": {
                        "result": "pass",
                        "finding": "passed",
                        "run_id": "R2",
                        "claim_tier": "OBSERVED-ONLY",
                        "evidence": [{"path": "candidate.png", "sha256": _sha256(cand_img), "role": "candidate"}],
                    }
                },
            },
        )
        bad_res, bad_code = task_guard.cmd_verify(ledger_path, bad_review)
        self.assertEqual(bad_code, 1)
        self.assertEqual(bad_res["status"], "hold")
        self.assertTrue(any("boilerplate_finding" in p for p in bad_res["problems"]))

        good_review = _write_json(
            self.root / "good_review.json",
            {
                "reviewer": "rev-b",
                "ledger_sha256": ledger_sha,
                "source_checked": True,
                "unlisted": [],
                "forbidden_checks": {
                    "F1": {"violated": False, "evidence": "camera.json sha256 verified unchanged across R2"}
                },
                "items": {
                    "REQ-1": {
                        "result": "pass",
                        "finding": "Measured candidate.png (64x64): luminance lifted from RGB 80 to 120 without clipping",
                        "run_id": "R2",
                        "claim_tier": "OBSERVED-ONLY",
                        "evidence": [{"path": "candidate.png", "sha256": _sha256(cand_img), "role": "candidate"}],
                    }
                },
            },
        )
        good_res, good_code = task_guard.cmd_verify(ledger_path, good_review)
        self.assertEqual(good_code, 0)
        self.assertEqual(good_res["status"], "eligible-for-release")


class TestVisualGateAndInstaller(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_pair(self) -> tuple[Path, Path, Path]:
        ref = self.root / "ref.png"
        base = self.root / "base.png"
        cand = self.root / "cand.png"

        im_base = Image.new("RGB", (240, 160), (70, 74, 80))
        im_cand = Image.new("RGB", (240, 160), (70, 74, 80))
        draw_cand = ImageDraw.Draw(im_cand)
        draw_cand.rectangle([20, 10, 110, 60], fill=(235, 236, 238))
        im_ref = im_cand.copy()

        im_ref.save(ref)
        im_base.save(base)
        im_cand.save(cand)
        return ref, base, cand

    def test_visual_gate_signals_and_marked_preview(self) -> None:
        _, base, cand = self._make_pair()
        rois = {
            "subject": {"candidate": [0.05, 0.05, 0.5, 0.45]},
            "protected": {"candidate": [0.55, 0.5, 0.95, 0.95]},
        }
        res = visual_gate.inspect_regions(
            visual_gate.display_image(base),
            visual_gate.display_image(cand),
            rois,
        )
        self.assertTrue(res["same_native_size"])
        self.assertGreater(res["regions"]["subject"]["mean_delta_e"], 10.0)
        self.assertEqual(res["regions"]["protected"]["mean_delta_e"], 0.0)
        self.assertTrue(any(f["id"] == "neutral-rise-subject" for f in res["flags"]))

        marked = self.root / "marked.png"
        visual_gate.marked_preview(visual_gate.display_image(cand), res["flags"], marked)
        self.assertTrue(marked.is_file())
        self.assertGreater(marked.stat().st_size, 0)

    def test_visual_gate_prepare_and_check_missing_observation(self) -> None:
        ref, base, cand = self._make_pair()
        # Ensure candidate differs from reference so revision check passes.
        im_ref = Image.open(ref)
        ImageDraw.Draw(im_ref).rectangle([130, 80, 200, 130], fill=(180, 150, 120))
        im_ref.save(ref)

        log_path = self.root / "render.log"
        log_path.write_text("Starting frame 0.\nClosing log - 0 error(s), 0 warning(s).\n", encoding="utf-8")

        plan_path = _write_json(
            self.root / "plan.json",
            {
                "view": "cam01",
                "stage": "lighting",
                "goal": "match ceiling cove fill",
                "accepted_id": "R1",
                "candidate_id": "R2",
                "operator": "op-a",
                "reviewer": "rev-b",
                "mode": "generic",
                "reference": "ref.png",
                "baseline": "base.png",
                "candidate": "cand.png",
                "native": ["render.log"],
                "compare_pixels": True,
                "regions": {
                    "subject": {"reference": [0.05, 0.05, 0.5, 0.45], "candidate": [0.05, 0.05, 0.5, 0.45]},
                    "protected": {"reference": [0.55, 0.5, 0.95, 0.95], "candidate": [0.55, 0.5, 0.95, 0.95]},
                },
            },
        )
        packet_dir = self.root / "packet"
        prep = visual_gate.prepare(plan_path, packet_dir)
        self.assertEqual(prep["status"], "awaiting-review")
        self.assertTrue((packet_dir / "bundle.json").is_file())
        self.assertTrue((packet_dir / "whole.jpg").is_file())

        check_res = visual_gate.check(packet_dir / "bundle.json", packet_dir / "review-template.json", expected_plan=plan_path)
        self.assertEqual(check_res["status"], "hold")
        self.assertTrue(any("Missing visual observation" in p for p in check_res["problems"]))

    def test_installer_core_group_and_skip_behavior(self) -> None:
        installer = _load_installer()
        catalog = installer.load_catalog()
        selected = installer.resolve_skills(catalog, "core", None)
        self.assertEqual(
            selected,
            ["render-review-lightweight", "task-and-visual-verification", "dcc-session-watchdog"],
        )

        target = self.root / "installed_skills"
        rc1 = installer.install_skills(selected, target, force=False, dry_run=False)
        self.assertEqual(rc1, 0)
        for name in selected:
            self.assertTrue((target / name / "SKILL.md").is_file())

        marker = target / "render-review-lightweight" / "marker.txt"
        marker.write_text("keep\n", encoding="utf-8")
        rc2 = installer.install_skills(selected, target, force=False, dry_run=False)
        self.assertEqual(rc2, 0)
        self.assertTrue(marker.is_file())

        rc3 = installer.install_skills(selected, target, force=True, dry_run=False)
        self.assertEqual(rc3, 0)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
