"""Tests for the diff-gated prompt export (cross-platform Phase 3, ADR-013).

Stdlib only; no network. Exercises the export through the public API and
through the CLI, on synthetic skill fixtures.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from league_harness import prompt_export

CLI = [sys.executable, "-m", "league_harness.cli"]

SKILL = """---
name: |
  league-tester-tinny-tim
description: |
  Load when a mission needs verification.
---

# League Tester: Tinny Tim

Reports to Test Owner, the mission owner, and Test Owner's deputy.

Base directory for this skill: /home/user/skills/league-tester-tinny-tim
Relative paths in this skill are relative to this base directory.

"""


def make_skills(root: Path, names, body=SKILL):
    for n in names:
        d = root / n
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(body.replace("league-tester-tinny-tim", n),
                                    encoding="utf-8")


class TransformTests(unittest.TestCase):
    def test_frontmatter_normalized_to_single_line_keys(self):
        out, _ = prompt_export.transform(SKILL, "league-tester-tinny-tim", None)
        self.assertIn("name: league-tester-tinny-tim\n", out)
        self.assertIn("description: Load when a mission needs verification.\n", out)
        self.assertNotIn("name: |", out)

    def test_vibe_wrapper_lines_dropped(self):
        out, _ = prompt_export.transform(SKILL, "league-tester-tinny-tim", None)
        self.assertNotIn("Base directory", out)
        self.assertNotIn("Relative paths", out)

    def test_provenance_header_present(self):
        out, _ = prompt_export.transform(SKILL, "league-tester-tinny-tim", None)
        self.assertTrue(out.startswith("<!-- Exported from the canonical Vibe skill "
                                       "league-tester-tinny-tim"))
        self.assertIn("--write -->", out)

    def test_de_personalize_with_pattern(self):
        # Synthetic name: the real owner's name must never appear in the repo
        # (CI de-personalization standing rule).
        text = "Reports to Test Owner and Test Owner's deputy."
        out, checked = prompt_export.de_personalize(text, "Test Owner")
        self.assertTrue(checked)
        self.assertNotIn("Test Owner", out)
        self.assertIn("the mission owner", out)
        self.assertIn("the mission owner's deputy", out)

    def test_de_personalize_drops_initialism_period_before_lowercase(self):
        # "Name B. says" must not become "the mission owner. says" —
        # the abbreviation period belongs to the name, not the sentence.
        out, checked = prompt_export.de_personalize(
            "Load when Test Owner. says hello. Reports to Test Owner.\nNext.",
            "Test Owner")
        self.assertTrue(checked)
        self.assertIn("the mission owner says hello", out)
        self.assertIn("the mission owner.\n", out)  # sentence end keeps period
        self.assertNotIn("owner. says", out)

    def test_de_personalize_keeps_sentence_end_period(self):
        out, _ = prompt_export.de_personalize(
            "It belongs to Test Owner.\nNew sentence.", "Test Owner")
        self.assertIn("the mission owner.\n", out)

    def test_de_personalize_without_pattern_is_visible_skip(self):
        text = "Reports to Test Owner."
        out, checked = prompt_export.de_personalize(text, None)
        self.assertFalse(checked)
        self.assertEqual(out, text)

    def test_default_pattern_reads_env(self):
        old = os.environ.get("OWNER_NAME")
        try:
            os.environ["OWNER_NAME"] = "Test Owner"
            self.assertEqual(prompt_export.default_pattern(), "Test Owner")
            os.environ.pop("OWNER_NAME")
            self.assertIsNone(prompt_export.default_pattern())
        finally:
            if old is not None:
                os.environ["OWNER_NAME"] = old
            else:
                os.environ.pop("OWNER_NAME", None)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.skills = self.root / "skills"
        self.out = self.root / "prompts"
        make_skills(self.skills, ["league-a", "league-b"])

    def tearDown(self):
        self.tmp.cleanup()

    def test_check_only_reports_added_without_writing(self):
        report = prompt_export.export(self.skills, self.out, write=False)
        self.assertEqual(sorted(report["added"]),
                         ["league-a.md", "league-b.md"])
        self.assertFalse(self.out.exists() or list(self.out.glob("*")))

    def test_write_creates_packs_then_unchanged(self):
        report = prompt_export.export(self.skills, self.out, write=True)
        self.assertEqual(len(report["added"]), 2)
        report2 = prompt_export.export(self.skills, self.out, write=True)
        self.assertEqual(report2["added"], [])
        self.assertEqual(report2["changed"], [])
        self.assertEqual(sorted(report2["unchanged"]),
                          ["league-a.md", "league-b.md"])
        # diff-gated: an unchanged pack keeps its original mtime
        pack = self.out / "league-a.md"
        mtime = pack.stat().st_mtime_ns
        prompt_export.export(self.skills, self.out, write=True)
        self.assertEqual(pack.stat().st_mtime_ns, mtime)

    def test_changed_skill_is_reported_and_rewritten(self):
        prompt_export.export(self.skills, self.out, write=True)
        (self.skills / "league-a" / "SKILL.md").write_text(
            SKILL.replace("league-a", "league-a").replace("verification",
                                                          "verification!"),
            encoding="utf-8")
        report = prompt_export.export(self.skills, self.out, write=True)
        self.assertEqual(report["changed"], ["league-a.md"])
        self.assertIn("verification!", (self.out / "league-a.md").read_text())

    def test_removed_skill_pack_is_reported_and_deleted(self):
        prompt_export.export(self.skills, self.out, write=True)
        (self.out / "league-orphan.md").write_text("stale", encoding="utf-8")
        report = prompt_export.export(self.skills, self.out, write=True)
        self.assertEqual(report["removed"], ["league-orphan.md"])
        self.assertFalse((self.out / "league-orphan.md").exists())

    def test_missing_skills_dir_rejected_cleanly(self):
        with self.assertRaises(ValueError):
            prompt_export.export(self.root / "nowhere", self.out)

    def test_no_league_skills_rejected_cleanly(self):
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(ValueError):
            prompt_export.export(empty, self.out)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.skills = self.root / "skills"
        self.out = self.root / "prompts"
        make_skills(self.skills, ["league-cli"])

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, env_pattern=None):
        env = os.environ.copy()
        env.pop("OWNER_NAME", None)
        if env_pattern is not None:
            env["OWNER_NAME"] = env_pattern
        return subprocess.run(CLI + ["export-prompts", "--skills-dir",
                                    str(self.skills), "--out", str(self.out)]
                              + list(args),
                             capture_output=True, text=True, env=env)

    def test_check_only_exit_1_on_drift(self):
        r = self.run_cli()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("added: league-cli.md", r.stdout)
        self.assertFalse(self.out.exists())

    def test_write_then_check_exit_0(self):
        r = self.run_cli("--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        r2 = self.run_cli()
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("unchanged", r2.stdout)

    def test_unconfigured_pattern_prints_visible_skip(self):
        r = self.run_cli("--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("de-personalization: SKIPPED", r.stdout)

    def test_env_pattern_depersonalizes_pack(self):
        r = self.run_cli("--write", env_pattern="Test Owner")
        self.assertEqual(r.returncode, 0, r.stderr)
        pack = (self.out / "league-cli.md").read_text(encoding="utf-8")
        self.assertNotIn("Test Owner", pack)
        self.assertIn("the mission owner", pack)
        self.assertNotIn("SKIPPED", r.stdout)

    def test_bad_skills_dir_exit_2_clean(self):
        r = self.run_cli()
        bad = subprocess.run(
            CLI + ["export-prompts", "--skills-dir",
                   str(self.root / "nowhere"), "--out", str(self.out)],
            capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("export-prompts:", bad.stderr)
        self.assertNotIn("Traceback", bad.stderr)
        self.assertEqual(r.returncode, 1)  # sanity: earlier run still drift


if __name__ == "__main__":
    unittest.main()
