"""Pipeline-level tests: full runs, bounce-back routing, human gates, roles. Run: python -m unittest"""

import json
import tempfile
import unittest
from pathlib import Path

from league_harness.agents import ROLES, VALID_ROLES
from league_harness.pipeline import DEFAULT_PIPELINE, Pipeline, load_mission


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
        mission = {"name": "t-human-no", "description": "test"}
        tmp = tempfile.mkdtemp()
        result = Pipeline(mission, tmp, lambda q, s: False).run()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stage"], "final-gate")
        self.assertIn("sign-off", result["reason"])

    def test_human_gate_passes_when_approved(self):
        mission = {"name": "t-human-yes", "description": "test"}
        result = make_pipeline(mission).run()
        self.assertEqual(result["status"], "complete")

    def test_mission_spec_validation(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write('{"name": "x", "description": "d"}')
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
            json.dump({"name": "cli-override", "description": "d"}, f)
        before = set(os.listdir(src_dir))
        rc = main(["run", spec_path, "--adapter", "mock",
                   "--auto-approve", "--out", tempfile.mkdtemp()])
        self.assertEqual(rc, 0)
        self.assertEqual(set(os.listdir(src_dir)), before)

    def test_default_pipeline_shape(self):
        names = [s["name"] for s in DEFAULT_PIPELINE]
        self.assertEqual(names[-1], "final-gate")  # human gate is always last
        self.assertIn("security", names)
        self.assertIn("qa", names)

    def test_owner_role_is_generic_default(self):
        # Regression: the final-gate role must be the generic 'owner' role,
        # not hardcoded to any person's name.
        final = [s for s in DEFAULT_PIPELINE if s["name"] == "final-gate"][0]
        self.assertEqual(final["role"], "owner")
        self.assertIn("owner", VALID_ROLES)
        self.assertNotIn("lemb", VALID_ROLES)
        self.assertNotIn("Lem B.", ROLES["owner"]["prompt"])
        self.assertNotIn("Lem B.", ROLES["owner"]["name"])


if __name__ == "__main__":
    unittest.main()
