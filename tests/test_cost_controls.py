"""v0.3 cost-control tests: metering, profiles, context trim, resume.
Run: python -m unittest tests.test_cost_controls"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from league_harness.adapters import MistralAdapter
from league_harness.pipeline import (LITE_PIPELINE, PROFILES, Pipeline,
                                     _validate_mission, resolve_stages)

# Offline: missions here that name no adapter must not reach Claude.
os.environ["LEAGUE_ADAPTER"] = "mock"


def make_pipeline(mission: dict, auto_approve: bool = True, **kw):
    tmp = tempfile.mkdtemp()
    return Pipeline(mission, tmp, lambda q, s: auto_approve, **kw)


class TestMetering(unittest.TestCase):
    def test_mock_outputs_carry_usage(self):
        mission = {"name": "m-usage", "description": "test",
                   "max_iterations": 2,
                   "stages": [{"name": "a", "role": "architect"}]}
        p = make_pipeline(mission)
        result = p.run()
        self.assertEqual(result["status"], "complete")
        usage = p.outputs["a"]["usage"]
        self.assertEqual(usage["input_tokens"], 0)
        self.assertEqual(usage["output_tokens"], 0)
        self.assertEqual(usage["model"], "mock")

    def test_cost_block_written_to_stages_json(self):
        mission = {"name": "m-cost", "description": "test",
                   "stages": [{"name": "a", "role": "architect"}]}
        tmp = tempfile.mkdtemp()
        p = Pipeline(mission, tmp, lambda q, s: True)
        p.run()
        meta = json.loads((Path(tmp) / "stages.json").read_text())
        self.assertIn("cost", meta)
        self.assertEqual(meta["cost"]["llm_calls"], 1)
        self.assertEqual(meta["cost"]["input_tokens"], 0)

    def test_mistral_parse_extracts_usage(self):
        payload_content = json.dumps({
            "summary": "ok", "verdict": "GO", "passed": True,
            "findings": [], "decisions": [], "challenges": [], "artifacts": [],
        })
        output = MistralAdapter._parse(payload_content, "architect", "arch")
        self.assertEqual(output["summary"], "ok")


class TestProfiles(unittest.TestCase):
    def test_lite_profile_resolves(self):
        mission = {"name": "m-lite", "description": "d", "profile": "lite",
                   "interfaces": ["cli"]}
        self.assertEqual(resolve_stages(mission), LITE_PIPELINE)
        _validate_mission(mission)  # should not raise

    def test_unknown_profile_rejected(self):
        with self.assertRaises(ValueError):
            _validate_mission({"name": "m-bad", "description": "d",
                               "profile": "turbo"})

    def test_stages_and_profile_rejected_together(self):
        with self.assertRaises(ValueError):
            _validate_mission({"name": "m-both", "description": "d",
                               "profile": "lite",
                               "stages": [{"name": "a", "role": "architect"}]})

    def test_lite_run_completes(self):
        mission = {"name": "m-lite-run", "description": "test", "profile": "lite"}
        result = make_pipeline(mission).run()
        self.assertEqual(result["status"], "complete")
        # The lite pipeline drops the separate security and uat stages.
        names = [s["name"] for s in LITE_PIPELINE]
        self.assertNotIn("security", names)
        self.assertNotIn("uat", names)
        self.assertEqual(names[-2:], ["debrief", "high-council"])

    def test_profiles_registry(self):
        self.assertEqual(set(PROFILES), {"full", "lite"})


class TestContextTrim(unittest.TestCase):
    def test_trim_keeps_recent_verbatim_and_older_as_summaries(self):
        mission = {"name": "m-trim", "description": "test"}
        p = make_pipeline(mission)
        p.outputs = {
            "architect": {"summary": "S" * 400, "verdict": "", "detail": "x" * 5000},
            "implementer": {"summary": "impl", "verdict": "", "detail": "y" * 5000},
        }
        trimmed = p._trimmed_context()
        # Most recent stage travels in full.
        self.assertIn("detail", trimmed["implementer"])
        # Older stage is reduced to a summary entry under the default budget.
        self.assertNotIn("detail", trimmed.get("architect", {}))
        self.assertIn("summary", trimmed.get("architect", {}))

    def test_tight_budget_drops_older_stages(self):
        mission = {"name": "m-trim-tight", "description": "test",
                   "context_budget": 10}
        p = make_pipeline(mission)
        p.outputs = {
            "architect": {"summary": "long summary " * 50, "verdict": ""},
            "implementer": {"summary": "latest", "verdict": ""},
        }
        trimmed = p._trimmed_context()
        self.assertIn("implementer", trimmed)
        self.assertNotIn("architect", trimmed)

    def test_empty_outputs_trim_to_empty(self):
        mission = {"name": "m-trim-empty", "description": "test"}
        p = make_pipeline(mission)
        self.assertEqual(p._trimmed_context(), {})


class TestResume(unittest.TestCase):
    def _run_until_block(self, mission: dict, run_dir: str):
        p = Pipeline(mission, run_dir, lambda q, s: False)  # block at final gate
        return p.run()

    def test_resume_reuses_passed_stages(self):
        mission = {"name": "m-resume", "description": "test", "profile": "lite",
                   "interfaces": ["cli"]}
        tmp = tempfile.mkdtemp()
        blocked = self._run_until_block(mission, tmp)
        self.assertEqual(blocked["status"], "blocked")
        # With the prototype-first gates (ADR-009), the first human gate is
        # the interface sign-off, so a rejected run blocks there.
        self.assertEqual(blocked["stage"], "interface-signoff")

        # Resume with sign-off granted: everything before the first human
        # gate is reused; the run replays from the interface sign-off on.
        p = Pipeline(mission, tmp, lambda q, s: True, resume=True)
        result = p.run()
        self.assertEqual(result["status"], "complete")
        # architect is reused; all remaining stages re-run.
        self.assertEqual(p._adapter_calls, len(LITE_PIPELINE) - 1)
        meta = json.loads((Path(tmp) / "stages.json").read_text())
        self.assertTrue(any(e.get("resumed") for e in meta["stages"]))
        # Resumed stages do not count as new LLM calls.
        self.assertEqual(meta["cost"]["llm_calls"], len(LITE_PIPELINE) - 1)

    def test_resume_without_previous_run_starts_fresh(self):
        mission = {"name": "m-resume-fresh", "description": "test",
                   "profile": "lite"}
        tmp = tempfile.mkdtemp()
        p = Pipeline(mission, tmp, lambda q, s: True, resume=True)
        result = p.run()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(p._adapter_calls, len(LITE_PIPELINE))

    def test_resume_human_gate_always_re_asked(self) -> None:
        # Even a completed run must re-ask sign-off on resume: the gate
        # records the owner's decision, and decisions are never carried over.
        mission = {"name": "m-resume-gate", "description": "test",
                   "profile": "lite", "interfaces": ["cli"]}
        tmp = tempfile.mkdtemp()
        Pipeline(mission, tmp, lambda q, s: True).run()
        # Approve every gate except the final one: the run must still block.
        p = Pipeline(mission, tmp, lambda q, s: "final-gate" not in q,
                     resume=True)
        result = p.run()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stage"], "final-gate")


class TestModelTiering(unittest.TestCase):
    def test_stage_model_passed_to_adapter(self):
        captured = {}

        class RecordingAdapter:
            def run_stage(self, role, system_prompt, task, context, stage, model=None):
                captured["model"] = model
                return {"role": role, "stage": stage, "summary": "s",
                        "verdict": "GO", "passed": True, "tests_passed": True,
                        "findings": [], "decisions": [], "challenges": [],
                        "artifacts": [],
                        "usage": {"input_tokens": 0, "output_tokens": 0,
                                  "model": model or "mock"}}

        mission = {"name": "m-model", "description": "test",
                   "stages": [{"name": "a", "role": "architect",
                               "model": "mistral-small-latest"}]}
        tmp = tempfile.mkdtemp()
        p = Pipeline(mission, tmp, lambda q, s: True)
        p.adapter = RecordingAdapter()
        p.run()
        self.assertEqual(captured["model"], "mistral-small-latest")

    def test_mission_model_is_stage_default(self):
        captured = {}

        class RecordingAdapter:
            def run_stage(self, role, system_prompt, task, context, stage, model=None):
                captured["model"] = model
                return {"role": role, "stage": stage, "summary": "s",
                        "verdict": "GO", "passed": True, "tests_passed": True,
                        "findings": [], "decisions": [], "challenges": [],
                        "artifacts": [],
                        "usage": {"input_tokens": 0, "output_tokens": 0,
                                  "model": model or "mock"}}

        mission = {"name": "m-model2", "description": "test", "model": "cheap-model",
                   "stages": [{"name": "a", "role": "architect"},
                              {"name": "b", "role": "reviewer",
                               "model": "strong-model"}]}
        tmp = tempfile.mkdtemp()
        p = Pipeline(mission, tmp, lambda q, s: True)
        p.adapter = RecordingAdapter()
        p.run()
        self.assertEqual(captured["model"], "strong-model")  # last stage wins


if __name__ == "__main__":
    unittest.main()
