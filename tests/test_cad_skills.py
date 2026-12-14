"""Unit tests for Commercial CAD Construction Drawing skills."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = REPO_ROOT / "skills"

try:
    import shapely  # noqa: F401
    HAS_SHAPELY = True
except ImportError:
    HAS_SHAPELY = False

try:
    import ezdxf  # noqa: F401
    HAS_EZDXF = True
except ImportError:
    HAS_EZDXF = False


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestCadRoutingAndOptions(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.flow = _load_module("cad_flow", SKILLS_DIR / "commercial-cad-plan" / "scripts" / "flow.py")
        cls.options = _load_module("cad_options", SKILLS_DIR / "commercial-cad-options" / "scripts" / "options.py")
        cls.uses = _load_module("cad_uses", SKILLS_DIR / "commercial-cad-room-use" / "scripts" / "uses.py")
        cls.ledger_mod = _load_module("cad_ledger", SKILLS_DIR / "commercial-cad-review" / "scripts" / "ledger.py")
        cls.model_plan = _load_module("cad_model_plan", SKILLS_DIR / "commercial-cad-translation" / "scripts" / "model_plan.py")

    def test_flow_routing_intents(self) -> None:
        self.assertEqual(self.flow.route({"goal": "review"}), ["commercial-cad-review"])
        self.assertEqual(self.flow.route({"goal": "intake"}), ["commercial-project-intake"])
        self.assertEqual(
            self.flow.route({"goal": "plan", "base_identified": True, "draft": True, "uses_checked": False}),
            ["commercial-cad-room-use"],
        )
        self.assertEqual(
            self.flow.route({"goal": "plan", "base_identified": True, "model": True, "relations_checked": False}),
            ["commercial-cad-translation"],
        )
        self.assertEqual(
            self.flow.route({"goal": "plan", "base_identified": True, "design_choice": True, "resolved": False}),
            ["commercial-cad-options"],
        )
        self.assertEqual(
            self.flow.route({"goal": "plan", "base_identified": True}),
            ["commercial-cad-layout"],
        )
        self.assertEqual(
            self.flow.route({"goal": "sheet", "base_identified": True, "plan_ready": True}),
            ["commercial-construction-detailing", "commercial-cad-review"],
        )

    def test_new_run_creates_directory_and_rejects_existing(self) -> None:
        import subprocess

        script = SKILLS_DIR / "commercial-cad-plan" / "scripts" / "new_run.py"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "rev-01"
            first = subprocess.run([sys.executable, "-B", str(script), str(target)], capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertTrue(target.is_dir())

            second = subprocess.run([sys.executable, "-B", str(script), str(target)], capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)

    def test_options_decide_defaults_choices_and_custom(self) -> None:
        task_path = SKILLS_DIR / "commercial-cad-options" / "references" / "south.json"
        task = json.loads(task_path.read_text(encoding="utf-8"))

        default_res = self.options.decide(task)
        self.assertEqual(default_res["choice"], 1)
        self.assertEqual(default_res["source"], "default")
        self.assertEqual(default_res["action"], "draft")
        self.assertEqual(len(default_res["card"]), 6)

        user_res = self.options.decide(task, choice=2)
        self.assertEqual(user_res["choice"], 2)
        self.assertEqual(user_res["source"], "user")
        self.assertEqual(user_res["action"], "draft")

        custom_res = self.options.decide(task, choice=4, custom="Keep 2400mm central corridor", previous=default_res)
        self.assertEqual(custom_res["choice"], 4)
        self.assertEqual(custom_res["action"], "check_custom")
        self.assertEqual(custom_res["supersedes"], 1)

        with self.assertRaises(ValueError):
            self.options.decide(task, choice=4, custom="   ")

    def test_room_use_normalization_and_conflict_detection(self) -> None:
        aliases = {self.uses.clean(v): k for k, arr in self.uses.NAMES.items() for v in arr}
        self.assertEqual(self.uses.purpose("Reception\n18.5 m2", aliases), "reception")
        self.assertEqual(self.uses.purpose("Conference Room (2)\n24 sqm", aliases), "meeting")
        self.assertEqual(self.uses.purpose("WC\n4.2 m²", aliases), "restroom")
        self.assertIsNone(self.uses.purpose("General construction note\nCheck ceiling height", aliases))

        rooms = {
            "rooms": [
                {"id": "R01"},
                {"id": "R02"},
                {"id": "R03"},
            ]
        }
        labels = {
            "sha256": "a" * 64,
            "labels": [
                {
                    "text": "Reception\n22.0 m2",
                    "layout": "Model",
                    "room": "R01",
                    "candidates": ["R01"],
                    "source_handle_path": ["H1"],
                    "layer": "A-TEXT",
                    "xy": [1000, 1000],
                },
                {
                    "text": "Storage\n6.0 m2",
                    "layout": "Model",
                    "room": "R02",
                    "candidates": ["R02"],
                    "source_handle_path": ["H2"],
                    "layer": "A-TEXT",
                    "xy": [3000, 1000],
                },
                {
                    "text": "Meeting Room",
                    "layout": "Model",
                    "room": "R03",
                    "candidates": ["R02", "R03"],
                    "source_handle_path": ["H3"],
                    "layer": "A-TEXT",
                    "xy": [5000, 1000],
                },
            ],
        }
        resolved = self.uses.resolve(labels, rooms)
        by_id = {row["id"]: row for row in resolved["rooms"]}
        self.assertEqual(by_id["R01"]["use"], "reception")
        self.assertEqual(by_id["R01"]["source"], "draft_text")
        self.assertEqual(by_id["R02"]["source"], "review_conflict")
        self.assertEqual(by_id["R03"]["source"], "review_conflict")
        self.assertEqual(len(resolved["unassigned"]), 1)

    def test_review_ledger_helpers_and_fallback_html(self) -> None:
        self.assertEqual(self.ledger_mod.ids(["A-101", "A-102"]), ["A-101", "A-102"])
        with self.assertRaises(ValueError):
            self.ledger_mod.ids(["A-101", "A-101"])

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            sample_file = out_dir / "sample.txt"
            sample_file.write_bytes(b"cad-ledger-test")
            self.assertEqual(self.ledger_mod.hashfile(sample_file), _sha256_bytes(b"cad-ledger-test"))
            self.assertEqual(self.ledger_mod.hashfile(out_dir / "missing.txt"), "MISSING")

            report_data = {
                "revision": "Rev-A",
                "run": "abc123def4567890",
                "version": "1.0",
                "status": "Check incomplete",
                "total": 1,
                "counts": {"pending": 1},
                "groups": {"Scope": {"pending": 1}},
                "remaining": ["scope/sheet"],
                "release": False,
                "rows": [
                    {
                        "id": "scope/sheet",
                        "location": "set",
                        "group": "Scope",
                        "expect": "Verify expected sheet scope",
                        "fix": "Supply sheet register",
                        "status": "pending",
                        "actual": "",
                        "ref": "",
                        "priority": "B",
                        "basis": "Brief",
                    }
                ],
            }
            self.ledger_mod.report(out_dir, report_data)
            html_file = out_dir / "report.html"
            self.assertTrue(html_file.is_file())
            html_text = html_file.read_text(encoding="utf-8")
            self.assertIn("Drawing Review Ledger", html_text)
            self.assertIn("Rev-A", html_text)

    def test_model_plan_compile_minimal_dwg_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_dwg = root / "base.dwg"
            base_dwg.write_bytes(b"AC1032-SYNTHETIC-BASE")
            base_sha = _sha256_bytes(base_dwg.read_bytes())

            plan_file = root / "plan.json"
            plan_file.write_text(
                json.dumps(
                    {
                        "shell_sha256": base_sha,
                        "rooms": [
                            {
                                "id": "R01",
                                "box": [0, 0, 4000, 3500],
                                "entry": "S",
                                "use": "office",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            draft_sha = "b" * 64
            uses_file = root / "uses.json"
            uses_file.write_text(
                json.dumps(
                    {
                        "draft_sha256": draft_sha,
                        "rooms": [
                            {
                                "id": "R01",
                                "use": "office",
                                "source": "draft_text",
                                "records": [{"text": "Office 14.0 m2"}],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "revision": "R01-compile",
                        "draft_sha256": draft_sha,
                        "base": {
                            "file": "base.dwg",
                            "sha256": _sha256_bytes(base_dwg.read_bytes()),
                            "source": "property_original_cad",
                            "confirmed_by": "survey-1",
                            "revision": "base-r1",
                            "unit": "mm",
                            "origin": "0,0",
                        },
                        "plan": {
                            "file": "plan.json",
                            "sha256": _sha256_bytes(plan_file.read_bytes()),
                            "source": "cad_design",
                        },
                        "uses": {
                            "file": "uses.json",
                            "sha256": _sha256_bytes(uses_file.read_bytes()),
                        },
                        "rooms": ["R01"],
                    }
                ),
                encoding="utf-8",
            )
            out_dir = root / "compiled"
            result = self.model_plan.compile_plan(manifest, out_dir)
            self.assertEqual(result["revision"], "R01-compile")
            self.assertTrue((out_dir / "design.json").is_file())
            self.assertTrue((out_dir / "intent.json").is_file())


class TestCadOptionalDependencies(unittest.TestCase):
    @unittest.skipUnless(HAS_EZDXF and importlib.util.find_spec("pypdf"), "Requires CAD dependencies")
    def test_audit_checks_pdf_bundle_page_count_and_size(self) -> None:
        import ezdxf
        from pypdf import PdfWriter

        audit = _load_module("cad_pdf_audit", SKILLS_DIR / "commercial-cad-review" / "scripts" / "audit.py")
        with tempfile.TemporaryDirectory() as tmp:
            dxf, pdf = Path(tmp) / "drawing.dxf", Path(tmp) / "print.pdf"
            ezdxf.new("R2010").saveas(dxf)
            writer = PdfWriter()
            writer.add_blank_page(width=210 * 72 / 25.4, height=297 * 72 / 25.4)
            with pdf.open("wb") as stream:
                writer.write(stream)
            entry = {"file": pdf.name, "sha256": _sha256_bytes(pdf.read_bytes()), "pages": 1, "paper_mm": [210, 297]}
            job = {"revision": "R1", "basis": "A4 register", "cold_sha256": _sha256_bytes(dxf.read_bytes()), "bundle": [entry]}
            report = audit.audit(dxf, job)
            self.assertIn("bundle", report["checks"])
            self.assertEqual(report["issues"], [])
            entry.update(pages=2, paper_mm=[297, 420])
            errors = {key for key, detail in audit.audit(dxf, job)["issues"]}
            self.assertEqual(errors, {"pdf_page_count", "paper_size_mismatch"})

    @unittest.skipUnless(HAS_SHAPELY, "shapely not installed; install requirements-cad.txt to run")
    def test_clearance_detects_motion_blocking_route(self) -> None:
        clearance = _load_module("cad_clearance", SKILLS_DIR / "commercial-cad-layout" / "scripts" / "clearance.py")
        job = json.loads((SKILLS_DIR / "commercial-cad-layout" / "references" / "activity.json").read_text(encoding="utf-8"))
        report = clearance.check(job)
        self.assertFalse(report["release"])
        self.assertEqual(len(report["zones"]), 1)
        zone = report["zones"][0]
        self.assertEqual(zone["status"], "revise")
        self.assertTrue(any(issue[0] == "motion_blocks_route" for issue in zone["issues"]))

    @unittest.skipUnless(HAS_EZDXF, "ezdxf not installed; install requirements-cad.txt to run")
    def test_audit_reads_synthetic_dxf(self) -> None:
        import ezdxf

        audit_mod = _load_module("cad_audit", SKILLS_DIR / "commercial-cad-review" / "scripts" / "audit.py")
        with tempfile.TemporaryDirectory() as tmp:
            dxf_path = Path(tmp) / "cold.dxf"
            doc = ezdxf.new("R2010")
            doc.header["$INSUNITS"] = 4
            msp = doc.modelspace()
            msp.add_line((0, 0), (4000, 0))
            doc.saveas(dxf_path)

            res = audit_mod.audit(dxf_path, None)
            self.assertEqual(res["unit"], 4)
            self.assertEqual(res["model"], 1)
            self.assertFalse(res["release"])


if __name__ == "__main__":
    unittest.main()
