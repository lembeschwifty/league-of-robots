"""Prototype-first standing order tests (ADR-009): the interface sign-off
and prototype review gates must sit between the architect and the
implementer, in both profiles, and must actually block without sign-off.

Run: python -m unittest
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from league_harness.pipeline import (
    DEFAULT_PIPELINE,
    LITE_PIPELINE,
    Pipeline,
    _validate_mission,
    load_mission,
)

# Offline: missions here that name no adapter must not reach Claude.
os.environ["LEAGUE_ADAPTER"] = "mock"


def make_pipeline(mission: dict, approve=True):
    tmp = tempfile.mkdtemp()
    return Pipeline(mission, tmp, lambda q, s: approve), tmp


class TestSpecValidation(unittest.TestCase):
    def test_interfaces_required(self):
        with self.assertRaises(ValueError):
            _validate_mission({"name": "m", "description": "d"})

    def test_interfaces_must_be_list(self):
        with self.assertRaises(ValueError):
            _validate_mission({"name": "m", "description": "d",
                               "interfaces": "cli"})

    def test_interfaces_must_be_ui_or_cli(self):
        with self.assertRaises(ValueError):
            _validate_mission({"name": "m", "description": "d",
                               "interfaces": ["web"]})

    def test_interfaces_no_duplicates(self):
        with self.assertRaises(ValueError):
            _validate_mission({"name": "m", "description": "d",
                               "interfaces": ["cli", "cli"]})

    def test_valid_interface_sets_accepted(self):
        for ok in (["cli"], ["ui"], ["ui", "cli"]):
            _validate_mission({"name": "m", "description": "d",
                               "interfaces": ok})

    def test_example_mission_specs_validate(self):
        here = Path(__file__).resolve().parents[1]
        for spec in sorted((here / "examples" / "missions").glob("*.json")):
            self.assertIsNotNone(load_mission(str(spec)), spec.name)


class TestPipelineShape(unittest.TestCase):
    def _gate_trio(self, stages):
        names = [s["name"] for s in stages]
        self.assertLess(names.index("architect"),
                        names.index("interface-signoff"))
        self.assertLess(names.index("interface-signoff"),
                        names.index("prototype"))
        self.assertLess(names.index("prototype"),
                        names.index("prototype-review"))
        self.assertLess(names.index("prototype-review"),
                        names.index("implementer"))
        by_name = {s["name"]: s for s in stages}
        self.assertEqual(by_name["interface-signoff"]["role"], "owner")
        self.assertEqual(by_name["interface-signoff"]["gate"]["type"], "human")
        self.assertEqual(by_name["prototype"]["role"], "implementer")
        self.assertEqual(by_name["prototype-review"]["role"], "owner")
        self.assertEqual(by_name["prototype-review"]["gate"]["type"], "human")

    def test_default_pipeline_has_prototype_gates(self):
        self._gate_trio(DEFAULT_PIPELINE)

    def test_lite_pipeline_has_prototype_gates(self):
        self._gate_trio(LITE_PIPELINE)


class TestGateBehavior(unittest.TestCase):
    def test_interface_signoff_blocks_before_any_build(self):
        mission = {"name": "t-pf-block", "description": "test",
                   "interfaces": ["ui", "cli"]}
        tmp = tempfile.mkdtemp()
        result = Pipeline(mission, tmp, lambda q, s: False).run()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stage"], "interface-signoff")
        stages = json.loads((Path(tmp) / "stages.json").read_text())
        names = [e["stage"] for e in stages["stages"]]
        # No build stage ran: the sign-off blocked before the prototype.
        self.assertNotIn("prototype", names)
        self.assertNotIn("implementer", names)

    def test_signoff_question_names_declared_interfaces(self):
        mission = {"name": "t-pf-q", "description": "test",
                   "interfaces": ["ui", "cli"]}
        questions = []
        tmp = tempfile.mkdtemp()
        Pipeline(mission, tmp, lambda q, s: questions.append(q) or True).run()
        signoff_q = next(q for q in questions if "interface-signoff" in q)
        self.assertIn("ui, cli", signoff_q)
        review_q = next(q for q in questions if "prototype-review" in q)
        self.assertIn("ui, cli", review_q)

    def test_prototype_review_blocks_between_prototype_and_build(self):
        mission = {"name": "t-pf-review", "description": "test",
                   "interfaces": ["cli"]}
        tmp = tempfile.mkdtemp()
        # Approve the interface sign-off, reject the prototype review.
        def gate(question, summary):
            return "interface-signoff" in question
        result = Pipeline(mission, tmp, gate).run()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stage"], "prototype-review")
        stages = json.loads((Path(tmp) / "stages.json").read_text())
        names = [e["stage"] for e in stages["stages"]]
        self.assertIn("prototype", names)
        self.assertNotIn("implementer", names)

    def test_full_signoff_completes_with_prototype_in_trail(self):
        mission = {"name": "t-pf-full", "description": "test",
                   "interfaces": ["ui", "cli"], "max_iterations": 3,
                   "simulate_failures": []}
        tmp = tempfile.mkdtemp()
        result = Pipeline(mission, tmp, lambda q, s: True).run()
        self.assertEqual(result["status"], "complete")
        stages = json.loads((Path(tmp) / "stages.json").read_text())
        names = [e["stage"] for e in stages["stages"]]
        self.assertIn("prototype", names)
        self.assertLess(names.index("interface-signoff"),
                        names.index("prototype"))
        self.assertLess(names.index("prototype-review"),
                        names.index("implementer"))

    def test_standing_order_in_prompts(self):
        from league_harness.agents import BASE_STANDING_ORDERS
        self.assertIn("Prototype-first", BASE_STANDING_ORDERS)


if __name__ == "__main__":
    unittest.main()
