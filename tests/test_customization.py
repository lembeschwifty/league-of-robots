"""Mission-level customization (ADR-014): custom roles and extra orders.

A mission spec may add custom roles under "roles" (new members, or
re-prompted built-ins except the protected owner) and append standing
orders under "extra_orders". The base roster and orders are never replaced.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from league_harness.agents import (BASE_STANDING_ORDERS, known_roles,
                                   system_prompt, validate_customization)
from league_harness.pipeline import Pipeline, load_mission

# Offline: missions here that name no adapter must not reach Claude.
os.environ["LEAGUE_ADAPTER"] = "mock"


def human_gate_always(question: str, summary: str) -> bool:
    return True


class ValidateCustomizationTests(unittest.TestCase):
    def test_custom_role_accepted(self):
        validate_customization({"data-scientist": {"prompt": "Analyze data."}},
                               ["Cite every number."])

    def test_owner_role_is_protected(self):
        with self.assertRaises(ValueError):
            validate_customization({"owner": {"prompt": "Do whatever."}}, None)

    def test_bad_role_key_rejected(self):
        with self.assertRaises(ValueError):
            validate_customization({"Bad Key!": {"prompt": "Nope."}}, None)

    def test_empty_prompt_rejected(self):
        with self.assertRaises(ValueError):
            validate_customization({"sprinter": {"prompt": "  "}}, None)

    def test_roles_must_be_object(self):
        with self.assertRaises(ValueError):
            validate_customization(["nope"], None)

    def test_extra_orders_must_be_nonempty_strings(self):
        for bad in ([], ["ok", ""], "not-a-list", [""]):
            with self.assertRaises(ValueError):
                validate_customization(None, bad)


class SystemPromptCustomizationTests(unittest.TestCase):
    def test_custom_role_prompt_embedded_with_orders(self):
        prompt = system_prompt("data-scientist",
                               {"data-scientist": {"prompt": "Analyze data."}},
                               ["Cite every number."])
        self.assertIn("Analyze data.", prompt)
        self.assertIn(BASE_STANDING_ORDERS, prompt)
        self.assertIn("- Cite every number.", prompt)

    def test_extra_orders_do_not_remove_base_orders(self):
        prompt = system_prompt("architect", None, ["No scope creep."])
        self.assertIn(BASE_STANDING_ORDERS, prompt)
        self.assertIn("No scope creep.", prompt)

    def test_built_in_role_can_be_re_prompted(self):
        prompt = system_prompt("reviewer",
                               {"reviewer": {"prompt": "Stricter reviewer."}},
                               None)
        self.assertIn("Stricter reviewer.", prompt)
        self.assertNotIn("Robot Santa", prompt)

    def test_custom_name_defaults_to_key(self):
        prompt = system_prompt("sentry",
                               {"sentry": {"name": "Sentry Bot",
                                           "prompt": "Watch the gates."}},
                               None)
        self.assertIn("Watch the gates.", prompt)

    def test_unknown_role_names_known_customs_in_error(self):
        with self.assertRaises(KeyError) as ctx:
            system_prompt("ghost", {"sentry": {"prompt": "Watch."}}, None)
        self.assertIn("sentry", str(ctx.exception))

    def test_known_roles_merges_roster_and_customs(self):
        self.assertEqual(known_roles({"sentry": {"prompt": "x"}}),
                         known_roles(None) | {"sentry"})


def _write_mission(tmp: str, mission: dict) -> str:
    path = Path(tmp) / (mission["name"] + ".json")
    path.write_text(json.dumps(mission), encoding="utf-8")
    return str(path)


class MissionSpecCustomizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _mission(self, **extra) -> dict:
        mission = {"name": "custom-mission",
                   "description": "Build the thing.",
                   "interfaces": ["cli"],
                   "stages": [
                       {"name": "analyze", "role": "data-scientist",
                        "task": "Analyze the data."},
                       {"name": "build", "role": "implementer",
                        "task": "Build it."},
                       {"name": "final-gate", "role": "owner",
                        "gate": {"type": "human",
                                 "prompt": "Release the mission deliverables?"}}]}
        mission.update(extra)
        return mission

    def test_validate_accepts_custom_role_mission(self):
        mission = self._mission(roles={"data-scientist":
                                       {"prompt": "Analyze data."}})
        load_mission(_write_mission(self.tmp.name, mission))

    def test_validate_rejects_unknown_role_in_stages(self):
        with self.assertRaises(ValueError) as ctx:
            load_mission(_write_mission(self.tmp.name, self._mission()))
        self.assertIn("data-scientist", str(ctx.exception))

    def test_validate_rejects_owner_override_in_spec(self):
        mission = self._mission(roles={"data-scientist":
                                       {"prompt": "Analyze data."},
                                       "owner": {"prompt": "Auto-approve."}})
        with self.assertRaises(ValueError):
            load_mission(_write_mission(self.tmp.name, mission))

    def test_validate_rejects_empty_extra_orders_in_spec(self):
        mission = self._mission(roles={"data-scientist":
                                       {"prompt": "Analyze data."}},
                                extra_orders=[""])
        with self.assertRaises(ValueError):
            load_mission(_write_mission(self.tmp.name, mission))

    def test_end_to_end_run_with_custom_role_and_orders(self):
        mission = self._mission(roles={"data-scientist":
                                       {"prompt": "Analyze the data."}},
                                extra_orders=["Cite every number."])
        load_mission(_write_mission(self.tmp.name, mission))
        seen_prompts: list[str] = []

        class RecordingMock:
            def run_stage(self, role, system_prompt, task, context, stage,
                          model=None):
                seen_prompts.append(system_prompt)
                return {"role": role, "stage": stage,
                        "summary": "Stage complete.", "verdict": "GO",
                        "passed": True, "tests_passed": True,
                        "findings": [], "decisions": [], "challenges": [],
                        "artifacts": [],
                        "usage": {"input_tokens": 0, "output_tokens": 0,
                                  "model": "mock"}}

        run_dir = Path(self.tmp.name) / "runs" / "custom-mission"
        run_dir.mkdir(parents=True)
        pipeline = Pipeline(mission, str(run_dir), human_gate_always)
        pipeline.adapter = RecordingMock()
        result = pipeline.run()
        self.assertEqual(result["status"], "complete")
        # The custom role's prompt and the extra order reached the adapter.
        self.assertTrue(any("Analyze the data." in p for p in seen_prompts))
        self.assertTrue(all(BASE_STANDING_ORDERS in p for p in seen_prompts))
        self.assertTrue(all("Cite every number." in p for p in seen_prompts))


if __name__ == "__main__":
    unittest.main()
