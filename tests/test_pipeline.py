"""Pipeline-level tests: full runs, bounce-back routing, human gates, roles. Run: python -m unittest"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from league_harness.agents import ROLES, VALID_ROLES
from league_harness.pipeline import DEFAULT_PIPELINE, Pipeline, load_mission

# Offline: missions here that name no adapter must not reach Claude.
os.environ["LEAGUE_ADAPTER"] = "mock"


def make_pipeline(mission: dict, auto_approve: bool = True):
    tmp = tempfile.mkdtemp()
    gate_handler = lambda q, s: auto_approve
    return Pipeline(mission, tmp, gate_handler)


class TestPipeline(unittest.TestCase):
    def test_clean_run_completes(self):
        mission = {"name": "t-clean", "description": "test", "max_iterations": 3}
        result = make_pipeline(mission).run()
        self.assertEqual(result["status"], "complete")

    def test_clean_run_produces_state_files(self):
        mission = {"name": "t-state", "description": "test"}
        tmp = tempfile.mkdtemp()
        Pipeline(mission, tmp, lambda q, s: True).run()
        self.assertTrue((Path(tmp) / "stages.json").exists())
        self.assertTrue((Path(tmp) / "decisions.md").exists())
        self.assertTrue((Path(tmp) / "challenges.md").exists())
        content = (Path(tmp) / "stages.json").read_text()
        self.assertIn("complete", content)

    def test_failing_gate_bounces_back_then_recovers(self):
        mission = {
            "name": "t-bounce",
            "description": "test with one simulated test failure",
            "max_iterations": 5,
            "simulate_failures": [{"stage": "test", "times": 1}],
        }
        result = make_pipeline(mission).run()
        # The simulated failure at 'test' bounces to 'implementer', fixes, and completes.
        self.assertEqual(result["status"], "complete")

    def test_persistent_failure_blocks_at_max_iterations(self):
        mission = {
            "name": "t-block",
            "description": "test with persistent failures",
            "max_iterations": 2,
            "simulate_failures": [{"stage": "test", "times": 99}],
        }
        result = make_pipeline(mission).run()
        self.assertEqual(result["status"], "blocked")
        self.assertIn("reason", result)

    def test_human_gate_blocks_when_not_approved(self):
        mission = {"name": "t-human-no", "description": "test",
                   "interfaces": ["ui", "cli"]}
        tmp = tempfile.mkdtemp()
        result = Pipeline(mission, tmp, lambda q, s: False).run()
        self.assertEqual(result["status"], "blocked")
        # With the prototype-first gates (ADR-009) the first human gate is
        # the interface sign-off, before any build code exists.
        self.assertEqual(result["stage"], "interface-signoff")
        self.assertIn("sign-off", result["reason"])

    def test_human_gate_passes_when_approved(self):
        mission = {"name": "t-human-yes", "description": "test"}
        result = make_pipeline(mission).run()
        self.assertEqual(result["status"], "complete")

    def test_mission_spec_validation(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write('{"name": "x", "description": "d", "interfaces": ["cli"]}')
            path = f.name
        mission = load_mission(path)
        self.assertEqual(mission["name"], "x")

    def test_invalid_mission_rejected(self):
        from league_harness.pipeline import _validate_mission
        with self.assertRaises(ValueError):
            _validate_mission({"description": "no name"})
        with self.assertRaises(ValueError):
            _validate_mission({"name": "x", "description": "d",
                               "stages": [{"name": "a", "role": "tester"},
                                          {"name": "a", "role": "reviewer"}]})

    def test_path_traversal_in_mission_name_rejected(self):
        from league_harness.pipeline import _validate_mission
        for bad in ("../../home", "a/b", ".hidden", "", "a " + "b" * 100):
            with self.assertRaises(ValueError, msg=bad):
                _validate_mission({"name": bad, "description": "d"})

    def test_cli_adapter_override_uses_temp_file(self):
        # Regression for the write-next-to-spec bug: --adapter must never
        # create files in the mission spec's directory.
        import os
        from league_harness.cli import main
        src_dir = tempfile.mkdtemp()
        spec_path = os.path.join(src_dir, "mission.json")
        with open(spec_path, "w") as f:
            json.dump({"name": "cli-override", "description": "d",
                       "interfaces": ["cli"]}, f)
        before = set(os.listdir(src_dir))
        rc = main(["run", spec_path, "--adapter", "mock",
                   "--auto-approve", "--out", tempfile.mkdtemp()])
        self.assertEqual(rc, 0)
        self.assertEqual(set(os.listdir(src_dir)), before)

    def test_default_pipeline_shape(self):
        names = [s["name"] for s in DEFAULT_PIPELINE]
        # Only the debrief (ADR-007) and the High Council's closing brief
        # (ADR-017) come after the human gate.
        self.assertEqual(names[names.index("final-gate") + 1:],
                         ["debrief", "high-council"])
        self.assertIn("final-gate", names)
        self.assertIn("uat", names)  # Fry's UAT stage
        self.assertIn("security", names)
        self.assertIn("qa", names)
        # The human gate still comes after every quality gate.
        self.assertLess(names.index("uat"), names.index("final-gate"))
        self.assertLess(names.index("release-prep"), names.index("final-gate"))

    def test_uat_stage_sits_between_qa_and_release_prep(self):
        # Fry runs user acceptance testing after Eddie's QA GO and before
        # release preparation; a UAT NO-GO bounces to the implementer.
        names = [s["name"] for s in DEFAULT_PIPELINE]
        self.assertLess(names.index("qa"), names.index("uat"))
        self.assertLess(names.index("uat"), names.index("release-prep"))
        uat = [s for s in DEFAULT_PIPELINE if s["name"] == "uat"][0]
        self.assertEqual(uat["role"], "uat")
        self.assertEqual(uat["gate"]["verdict"], "GO")
        self.assertEqual(uat["gate"]["bounce_to"], "implementer")

    def test_fry_role_registered(self):
        self.assertIn("uat", VALID_ROLES)
        self.assertEqual(ROLES["uat"]["name"], "Fry")
        prompt = ROLES["uat"]["prompt"]
        self.assertIn("user acceptance", prompt.lower())
        self.assertIn("edge", prompt.lower())

    def test_uat_gate_failure_bounces_to_implementer_then_recovers(self):
        mission = {
            "name": "t-uat-bounce",
            "description": "test with one simulated UAT failure",
            "max_iterations": 5,
            "simulate_failures": [{"stage": "uat", "times": 1}],
        }
        result = make_pipeline(mission).run()
        # The simulated UAT failure bounces to 'implementer', fixes, and completes.
        self.assertEqual(result["status"], "complete")

    def test_debrief_runs_after_sign_off_and_is_recorded(self):
        # The debrief is a post-sign-off informational stage: it only runs
        # after the owner approves, and its output lands in the paper trail.
        mission = {"name": "t-debrief", "description": "test"}
        tmp = tempfile.mkdtemp()
        result = Pipeline(mission, tmp, lambda q, s: True).run()
        self.assertEqual(result["status"], "complete")
        stages = json.loads((Path(tmp) / "stages.json").read_text())
        stage_names = [s["stage"] for s in stages["stages"]]
        self.assertIn("debrief", stage_names)
        self.assertLess(stage_names.index("final-gate"), stage_names.index("debrief"))
        debrief = [s for s in stages["stages"] if s["stage"] == "debrief"][0]
        self.assertEqual(debrief["role"], "supervisor")
        # No sign-off, no debrief: the run blocks at the final gate.
        result_blocked = Pipeline({"name": "t-debrief-no", "description": "test"},
                                   tempfile.mkdtemp(), lambda q, s: False).run()
        self.assertEqual(result_blocked["status"], "blocked")

    def test_owner_role_is_generic_default(self):
        # Regression: the final-gate role must be the generic 'owner' role,
        # not hardcoded to any person's name.
        final = [s for s in DEFAULT_PIPELINE if s["name"] == "final-gate"][0]
        self.assertEqual(final["role"], "owner")
        self.assertIn("owner", VALID_ROLES)
        self.assertEqual(ROLES["owner"]["name"], "Mission Owner")
        self.assertIn("mission owner", ROLES["owner"]["prompt"].lower())


if __name__ == "__main__":
    unittest.main()
