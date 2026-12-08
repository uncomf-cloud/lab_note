# -*- coding: utf-8 -*-
"""Unit tests for lab_note Frontmatter preservation and complete/reassay lifecycle."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

LAB_NOTE_ROOT = Path(__file__).resolve().parents[1]
if str(LAB_NOTE_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_NOTE_ROOT))

import storage
import mcp_server

VERIFY_SCRIPT = Path(r"C:\Users\uncom\Documents\Antigravity\laboratory\shared\scripts")
if str(VERIFY_SCRIPT) not in sys.path:
    sys.path.insert(0, str(VERIFY_SCRIPT))
import verify_artifact_format


class TestLabNoteLifecycle(unittest.TestCase):
    """Verify traceability metadata preservation, complete_experiment, and reassay_experiment."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._orig_ws = storage.LAB_WORKSPACE_PATH
        self._orig_proj = storage.PROJECTS_DIR
        self._orig_shared = storage.SHARED_PROTOCOLS_DIR
        self._orig_proto = storage.PROTOCOLS_DIR

        storage.LAB_WORKSPACE_PATH = self.tmp
        storage.PROJECTS_DIR = self.tmp / "projects"
        storage.SHARED_PROTOCOLS_DIR = self.tmp / "shared" / "protocols"
        storage.PROTOCOLS_DIR = storage.SHARED_PROTOCOLS_DIR
        storage.ensure_workspace_dirs()

        self.project_id = "01_tNP_assay"
        (storage.PROJECTS_DIR / self.project_id).mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        storage.LAB_WORKSPACE_PATH = self._orig_ws
        storage.PROJECTS_DIR = self._orig_proj
        storage.SHARED_PROTOCOLS_DIR = self._orig_shared
        storage.PROTOCOLS_DIR = self._orig_proto
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_update_experiment_preserves_traceability_frontmatter(self):
        created = json.loads(
            mcp_server.create_experiment(
                project_id=self.project_id,
                title="tNP捕捉ELISA条件検討",
                author="protocol-designer",
                tags=["ELISA", "NT-proBNP"],
                summary="固相化濃度と反応温度の最適化",
                design_ref="experiments/designs/study_spec.json",
                source_refs=["[#Smith_2024]"],
                reagent_lots=["抗NT-proBNP抗体（HyTest, Lot#2026A）"],
            )
        )
        self.assertEqual(created["status"], "success")
        exp_id = created["experiment"]["id"]

        updated = json.loads(
            mcp_server.update_experiment(
                project_id=self.project_id,
                experiment_id=exp_id,
                title="tNP捕捉ELISA条件検討",
                content="## 目的\n- 最適化検討\n\n## 実験手順・方法\n- [x] 測定\n\n## 結果\n- OD450 = 1.25\n\n## 考察\n良好。",
                status="in_progress",
            )
        )
        self.assertEqual(updated["status"], "success")
        exp = updated["experiment"]
        self.assertEqual(exp["tags"], ["ELISA", "NT-proBNP"])
        self.assertEqual(exp["design_ref"], "experiments/designs/study_spec.json")
        self.assertEqual(exp["source_refs"], ["[#Smith_2024]"])
        self.assertEqual(exp["reagent_lots"], ["抗NT-proBNP抗体（HyTest, Lot#2026A）"])

    def test_complete_and_reassay_experiment_lifecycle(self):
        created = json.loads(
            mcp_server.create_experiment(
                project_id=self.project_id,
                title="交差反応確認試験",
                author="protocol-designer",
                tags=["ELISA", "交差性"],
                summary="陽性・陰性対照との交差反応性確認",
                design_ref="experiments/designs/doe.csv",
                source_refs=["[#Tanaka_2025]"],
                reagent_lots=["標準抗原（Lot#A1）"],
            )
        )
        exp_id = created["experiment"]["id"]
        exp_dir = Path(created["experiment"]["dir_path"])

        # Fails without rawdata when require_rawdata=True
        blocked = json.loads(
            mcp_server.complete_experiment(
                project_id=self.project_id,
                experiment_id=exp_id,
                conclusion_note="判定可能データあり",
                reviewer="data-reviewer",
                require_rawdata=True,
            )
        )
        self.assertEqual(blocked["status"], "error")
        self.assertIn("rawdata/", blocked["message"])

        # Place raw data file and complete
        (exp_dir / "rawdata" / "plate_01.csv").write_text("well,od\nA1,1.12\n", encoding="utf-8")
        completed = json.loads(
            mcp_server.complete_experiment(
                project_id=self.project_id,
                experiment_id=exp_id,
                conclusion_note="一部ウェルでCV高値（18.5%）。再検推奨。",
                reviewer="data-reviewer",
                require_rawdata=True,
            )
        )
        self.assertEqual(completed["status"], "success")
        comp_exp = completed["experiment"]
        self.assertEqual(comp_exp["status"], "completed")
        self.assertEqual(comp_exp["reviewer"], "data-reviewer")
        self.assertTrue(bool(comp_exp.get("completed_at")))
        self.assertIn("completed", comp_exp["dir_path"].replace("\\", "/"))
        self.assertEqual(comp_exp["design_ref"], "experiments/designs/doe.csv")

        parent_note_before = (Path(comp_exp["dir_path"]) / "note.md").read_text(encoding="utf-8")

        # Calling complete_experiment again is rejected (immutable)
        second = json.loads(
            mcp_server.complete_experiment(project_id=self.project_id, experiment_id=exp_id)
        )
        self.assertEqual(second["status"], "error")

        # Create re-assay from completed experiment
        reassay = json.loads(
            mcp_server.reassay_experiment(
                project_id=self.project_id,
                experiment_id=exp_id,
                reason="CV 18.5% 超過のため同一条件で再測定",
                modifications="洗浄工程のデカント回数を3回へ統一する",
                author="protocol-designer",
            )
        )
        self.assertEqual(reassay["status"], "success")
        re_exp = reassay["experiment"]
        re_dir = Path(re_exp["dir_path"])
        self.assertEqual(re_exp["status"], "in_progress")
        self.assertIn("in_progress", re_exp["dir_path"].replace("\\", "/"))
        self.assertEqual(re_exp["parent_experiment_id"], exp_id)
        self.assertIn("CV 18.5%", re_exp["reassay_reason"])
        self.assertEqual(re_exp["design_ref"], "experiments/designs/doe.csv")
        self.assertEqual(re_exp["source_refs"], ["[#Tanaka_2025]"])
        self.assertEqual(re_exp["reagent_lots"], ["標準抗原（Lot#A1）"])
        self.assertLessEqual(len(re_exp["title"]), 30)
        self.assertLessEqual(len(re_exp["summary"]), 50)
        self.assertFalse((re_dir / "rawdata" / "plate_01.csv").exists())

        # Parent completed note.md must remain untouched
        parent_note_after = (Path(comp_exp["dir_path"]) / "note.md").read_text(encoding="utf-8")
        self.assertEqual(parent_note_before, parent_note_after)

        # Generated re-assay note.md passes laboratory verify_artifact_format
        passed, fmt_errors = verify_artifact_format.verify_single_file(re_dir / "note.md")
        self.assertTrue(passed, f"Unexpected format errors: {fmt_errors}")
        self.assertEqual(fmt_errors, [])


if __name__ == "__main__":
    unittest.main()
