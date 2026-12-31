import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from league_harness.adapters import AdapterError
from league_harness.model_ports import OutOfCredit
from league_harness.pipeline import Pipeline


class ResearchTests(unittest.TestCase):
    def run_case(self, quotes):
        with tempfile.TemporaryDirectory() as folder:
            stage = dict(name="watch", role="reviewer", research_sources={"A": "42 cases"})
            pipe = Pipeline(dict(name="watch", description="Count", adapter="mock", stages=[stage]),
                            folder, lambda *_: self.fail("unexpected approval"))
            pipe.adapter.run_stage = Mock(side_effect=[
                dict(summary="Count", findings=[q], verdict="GO", passed=True,
                     usage=dict(input_tokens=3, output_tokens=2, model="fake"))
                for q in quotes])
            status = pipe.run()["status"]
            return status, pipe.outputs["watch"]

    def test_supported(self):
        status, out = self.run_case(["question", "A | 42 cases"])
        self.assertEqual(status, "complete")
        self.assertEqual(len(out["research_trace"]), 2)

    def test_peer(self):
        status, out = self.run_case(["question", "A | 41", "check count", "A | 42"])
        self.assertEqual(status, "complete")
        self.assertEqual(out["research_trace"][2]["role"], "qa")
        self.assertEqual(out["usage"]["input_tokens"], 12)

    def test_unresolved(self):
        status, out = self.run_case(["B | 42"] * 4)
        self.assertEqual(status, "blocked")
        self.assertFalse(out["passed"])

    def test_a_backup_takes_over_without_credit(self):
        with tempfile.TemporaryDirectory() as folder:
            stage = dict(name="watch", role="reviewer", research_sources={"A": "42 cases"})
            pipe = Pipeline(dict(name="watch", description="Count", adapter="mock", stages=[stage]),
                            folder, lambda *_: True)
            pipe.adapter.run_stage = Mock(side_effect=OutOfCredit("no credit"))
            backup = Mock()
            backup.run_stage.return_value = dict(
                summary="Count", findings=["A | 42 cases"], verdict="GO", passed=True)
            pipe.backups = [dict(label="Backup", name="backup", adapter=backup, model=None)]
            self.assertEqual(pipe.run()["status"], "complete")
            self.assertEqual(pipe.outputs["watch"]["stand_in"]["by"], "Backup")

    def test_a_failed_call_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            stage = dict(name="watch", role="reviewer", research_sources={"A": "42 cases"})
            pipe = Pipeline(dict(name="watch", description="Count", adapter="mock", stages=[stage]),
                            folder, lambda *_: True)
            pipe.adapter.run_stage = Mock(side_effect=AdapterError("down"))
            self.assertEqual(pipe.run()["status"], "blocked")
            self.assertEqual(pipe.adapter.run_stage.call_count, 1)

    def test_resume_repeats_unfinished_work(self):
        """Neither stage has a gate, so only the output says it failed."""
        for extra, output in ((dict(research_sources={"A": "42"}),
                               dict(research_status="unresolved")),
                              ({}, dict(adapter_error=True))):
            with self.subTest(output), tempfile.TemporaryDirectory() as folder:
                (Path(folder) / "stages.jsonl").write_text(
                    json.dumps(dict(stage="watch", output=output)) + "\n",
                    encoding="utf-8")
                stage = dict(name="watch", role="reviewer", **extra)
                pipe = Pipeline(dict(name="watch", description="Count", adapter="mock", stages=[stage]),
                                folder, lambda *_: True, resume=True)
                pipe.adapter.run_stage = Mock(return_value=dict(
                    summary="Count", findings=["A | 42"], verdict="GO", passed=True))
                self.assertEqual(pipe.run()["status"], "complete")
                self.assertTrue(pipe.adapter.run_stage.called)
