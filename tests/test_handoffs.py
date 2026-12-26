"""Handoff and prompt-loading tests (ADR-016): every role sees the work it
judges, a fix is re-checked by everyone in between, and built-in roles run
on their full prompt pack.

Run: python -m unittest tests.test_handoffs
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from league_harness import agents
from league_harness.agents import (BASE_STANDING_ORDERS, HARNESS_NOTE,
                                   PROMPTS_DIR, ROLE_PACKS, ROLES, load_pack,
                                   prompt_record, system_prompt)
from league_harness.gates import GateError
from league_harness.model_ports import DEFAULT_CONTEXT_CHARS
from league_harness.pipeline import (CONTEXT_DELIVERABLE_CLAMP, Pipeline,
                                     _validate_mission, load_mission)

# Offline: missions here that name no adapter must not reach Claude.
os.environ["LEAGUE_ADAPTER"] = "mock"

REPO = Path(__file__).resolve().parents[1]


class RecordingAdapter:
    """Answers GO, except for the first N runs of the stages in `fail`."""

    def __init__(self, fail=None):
        self.fail = dict(fail or {})
        self.calls = []

    def run_stage(self, role, system_prompt, task, context, stage, model=None):
        run = 1 + sum(c["stage"] == stage for c in self.calls)
        ok = self.fail.get(stage, 0) < run
        self.calls.append({"stage": stage, "task": task,
                           "system": system_prompt,
                           "outputs": context["outputs"]})
        return {"role": role, "stage": stage, "summary": f"{stage} summary",
                "verdict": "GO" if ok else "NO-GO", "passed": ok,
                "tests_passed": ok,
                "findings": [] if ok else [f"finding from {stage}"],
                "decisions": [], "challenges": [], "artifacts": [],
                "deliverable": f"{stage} work v{run}"}


def run(fail=None, approve=lambda q, s: True, **extra):
    mission = {"name": "t-handoff", "description": "Build a converter.",
               "interfaces": ["cli"], **extra}
    p = Pipeline(mission, tempfile.mkdtemp(), approve)
    p.adapter = RecordingAdapter(fail)
    return p.run(), p


def order(p):
    return [c["stage"] for c in p.adapter.calls]


def calls(p, stage):
    return [c for c in p.adapter.calls if c["stage"] == stage]


class TestHandoffs(unittest.TestCase):
    def test_builder_sees_the_full_design_and_approved_prototype(self):
        _, p = run()
        seen = calls(p, "implementer")[0]["outputs"]
        self.assertEqual(seen["architect"]["deliverable"], "architect work v1")
        self.assertEqual(seen["prototype"]["deliverable"], "prototype work v1")

    def test_every_checker_sees_the_full_design_and_build(self):
        _, p = run()
        for stage in ("test", "review", "security", "qa", "uat"):
            seen = calls(p, stage)[0]["outputs"]
            self.assertEqual(seen["architect"]["deliverable"],
                             "architect work v1", stage)
            self.assertEqual(seen["implementer"]["deliverable"],
                             "implementer work v1", stage)

    def test_long_deliverable_is_cut_with_a_visible_marker(self):
        out = Pipeline._clamp_output(
            {"deliverable": "x" * (CONTEXT_DELIVERABLE_CLAMP + 7)})
        self.assertIn("7 more characters not shown", out["deliverable"])

    def test_tight_budget_drops_the_oldest_summaries_first(self):
        _, p = run(context_budget=120)
        p.outputs = {n: {"summary": n, "verdict": ""}
                     for n in ("a", "b", "c", "d", "e", "f")}
        kept = list(p._trimmed_context())
        self.assertEqual(kept, ["a", "b", "c", "d", "e", "f"][-len(kept):])
        self.assertLess(len(kept), 6)

    def test_mission_brief_and_goal_reach_every_stage(self):
        _, p = run(goal="Convert 100C to Fahrenheit.", profile="lite")
        for call in p.adapter.calls:
            self.assertIn("Build a converter.", call["task"], call["stage"])
            self.assertIn("Convert 100C", call["task"], call["stage"])

    def test_live_validation_goal_is_used(self):
        mission = load_mission(
            str(REPO / "examples/missions/live-validation.json"))
        mission["adapter"] = "mock"
        p = Pipeline(mission, tempfile.mkdtemp(), lambda q, s: True)
        p.adapter = RecordingAdapter()
        p.run()
        self.assertIn("tempc", p.adapter.calls[0]["task"])

    def test_bad_goal_rejected(self):
        with self.assertRaises(ValueError):
            _validate_mission({"name": "m", "description": "d",
                               "interfaces": ["cli"], "goal": ["x"]})


class TestQaSeesTheTests(unittest.TestCase):
    def test_qa_gets_the_test_code_in_both_profiles(self):
        for profile in ("full", "lite"):
            _, p = run(profile=profile)
            qa = next(c for c in p.adapter.calls if c["stage"] == "qa")
            self.assertEqual(qa["outputs"]["test"].get("deliverable"),
                             "test work v1", profile)


class TestHighCouncil(unittest.TestCase):
    def test_council_closes_both_profiles_with_debrief_and_model_use(self):
        for profile in ("full", "lite"):
            result, p = run(profile=profile)
            self.assertEqual(result["status"], "complete")
            last = p.adapter.calls[-1]
            self.assertEqual(last["stage"], "high-council")
            self.assertIn("Robot Elders", last["system"])
            self.assertEqual(last["outputs"]["debrief"]["deliverable"],
                             "debrief work v1")
            self.assertIn("- implementer: ", last["task"])

    def test_no_sign_off_means_no_council(self):
        _, p = run(approve=lambda q, s: "final-gate" not in q)
        self.assertNotIn("high-council", order(p))

    def test_a_council_no_go_cannot_block_a_released_mission(self):
        result, _ = run(fail={"high-council": 99})
        self.assertEqual(result["status"], "complete")


class TestReplay(unittest.TestCase):
    def test_qa_failure_reaches_the_builder_and_is_retested(self):
        result, p = run(fail={"qa": 1})
        self.assertEqual(result["status"], "complete")
        o = order(p)
        between = o[o.index("qa") + 1:len(o) - o[::-1].index("qa")]
        self.assertEqual(between[:3], ["architect", "implementer", "test"])
        self.assertEqual(set(between[3:5]), {"review", "security"})
        self.assertEqual(between[5:], ["qa"])
        self.assertIn("finding from qa", calls(p, "architect")[1]["task"])

    def test_fix_after_review_is_retested(self):
        _, p = run(fail={"review": 1})
        self.assertEqual(len(calls(p, "test")), 2)
        self.assertIn("finding from review", calls(p, "implementer")[1]["task"])

    def test_recheck_sees_the_new_build_and_its_own_findings(self):
        _, p = run(fail={"test": 1})
        seen = calls(p, "test")[1]["outputs"]
        self.assertEqual(seen["implementer"]["deliverable"],
                         "implementer work v2")
        self.assertEqual(seen["test"]["findings"], ["finding from test"])

    def test_builder_sees_its_own_previous_build_when_fixing(self):
        _, p = run(fail={"uat": 1})
        seen = calls(p, "implementer")[1]["outputs"]
        self.assertEqual(seen["implementer"]["deliverable"],
                         "implementer work v1")

    def test_owner_is_not_asked_twice_during_a_replay(self):
        asked = []
        run(fail={"qa": 1}, approve=lambda q, s: asked.append(q) or True)
        self.assertEqual(len(asked), 3)

    def test_failures_are_capped_across_the_whole_run(self):
        result, p = run(fail={s: 99 for s in ("qa",)}, max_iterations=3)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stage"], "qa")
        self.assertEqual(len(calls(p, "qa")), 3)
        self.assertEqual(len(calls(p, "architect")), 3)

    def test_nested_failures_recover(self):
        result, p = run(fail={"qa": 1, "review": 2, "test": 2}, max_iterations=3)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(order(p)[-1], "high-council")

    def test_bounce_forward_is_rejected(self):
        with self.assertRaises(GateError):
            run(stages=[
                {"name": "a", "role": "tester",
                 "gate": {"type": "require_flag", "flag": "tests_passed",
                          "bounce_to": "b"}},
                {"name": "b", "role": "implementer"}])


class TestResumeFreshness(unittest.TestCase):
    STAGES = [{"name": "build", "role": "implementer"},
              {"name": "test", "role": "tester",
               "gate": {"type": "require_flag", "flag": "tests_passed",
                        "bounce_to": "build"}},
              {"name": "ship", "role": "owner",
               "gate": {"type": "human", "prompt": "Ship?"}}]

    def _resume(self, trail):
        tmp = tempfile.mkdtemp()
        with open(Path(tmp) / "stages.jsonl", "w", encoding="utf-8") as f:
            for stage, version, ok in trail:
                f.write(json.dumps({"stage": stage, "output": {
                    "deliverable": version, "tests_passed": ok}}) + "\n")
        p = Pipeline({"name": "t-resume", "description": "d",
                      "stages": self.STAGES}, tmp, lambda q, s: True,
                     resume=True)
        p.adapter = RecordingAdapter()
        self.assertEqual(p.run()["status"], "complete")
        return p

    def test_latest_build_is_reused(self):
        p = self._resume([("build", "v1", True), ("test", "", False),
                          ("build", "v2", True), ("test", "", True)])
        self.assertEqual(order(p), ["ship"])
        self.assertEqual(p.outputs["build"]["deliverable"], "v2")

    def test_pass_on_an_older_build_is_not_reused(self):
        p = self._resume([("build", "v1", True), ("test", "", True),
                          ("build", "v2", True)])
        self.assertEqual(order(p), ["test", "ship"])

    def test_a_whole_small_build_reaches_every_reader(self):
        """Live missions cut builds of 28,000 and 47,000 characters. QA gets
        the design, the build and the tests, so three must fit together."""
        work = "x" * 53000
        self.assertEqual(Pipeline._clamp_output({"deliverable": work}),
                         {"deliverable": work})
        self.assertLess(3 * CONTEXT_DELIVERABLE_CLAMP, DEFAULT_CONTEXT_CHARS)

    def test_cut_lists_say_how_much_is_missing(self):
        findings = [f"finding {n}" for n in range(30)]
        self.assertEqual(Pipeline._clamp_output({"findings": findings})["findings"],
                         findings[:25] + ["[...5 more not shown...]"])
        self.assertEqual(Pipeline._clamp_output({"findings": findings[:25]}),
                         {"findings": findings[:25]})

    def test_release_planning_sees_every_open_condition(self):
        _, p = run()
        seen = calls(p, "release-prep")[0]["outputs"]
        for stage in ("implementer", "test", "security", "qa"):
            self.assertEqual(seen[stage]["deliverable"], f"{stage} work v1", stage)

    def test_plain_sentences_in_the_paper_trail_are_kept(self):
        _, p = run()
        p._record_paper_trail({"decisions": ["Ship it as one file."],
                               "challenges": "Why not two files?"})
        run_dir = Path(p.state.run_dir)
        self.assertIn("- **Decision**: Ship it as one file.",
                      (run_dir / "decisions.md").read_text(encoding="utf-8"))
        self.assertIn("- **Question**: Why not two files?",
                      (run_dir / "challenges.md").read_text(encoding="utf-8"))


class TestPromptPacks(unittest.TestCase):
    def test_every_built_in_role_except_the_owner_has_a_pack(self):
        self.assertEqual(set(ROLE_PACKS), set(ROLES) - {"owner"})
        for role, filename in ROLE_PACKS.items():
            self.assertTrue((PROMPTS_DIR / filename).is_file(), filename)
            pack = load_pack(role)
            self.assertTrue(pack.startswith("# "), role)
            self.assertIn("## Role contract", pack, role)
            self.assertNotIn("## Standing orders", pack, role)
            self.assertNotIn("<!--", pack, role)

    def test_full_prompt_reaches_the_model_and_is_recorded(self):
        _, p = run()
        self.assertIn("Blocking (must fix)", calls(p, "review")[0]["system"])
        entries = [json.loads(line) for line in
                   (Path(p.state.run_dir) / "stages.jsonl")
                   .read_text(encoding="utf-8").splitlines()]
        review = next(e for e in entries if e["stage"] == "review")
        self.assertEqual(review["prompt"]["source"],
                         "prompts/league-reviewer-robot-santa.md")
        self.assertEqual(len(review["prompt"]["sha256"]), 12)

    def test_short_mode_keeps_the_short_prompt(self):
        _, p = run(prompts="short")
        system = calls(p, "review")[0]["system"]
        self.assertIn(ROLES["reviewer"]["prompt"], system)
        self.assertNotIn("Blocking (must fix)", system)

    def test_invalid_prompt_mode_rejected(self):
        with self.assertRaises(ValueError):
            run(prompts="long")

    def test_missing_pack_falls_back_visibly(self):
        with mock.patch.object(agents, "PROMPTS_DIR", Path("/nonexistent")):
            self.assertIn("missing", prompt_record("tester")["source"])
            self.assertIn(ROLES["tester"]["prompt"], system_prompt("tester"))

    def test_custom_prompt_wins_over_the_pack(self):
        custom = {"reviewer": {"prompt": "Stricter reviewer."}}
        self.assertNotIn("Robot Santa", system_prompt("reviewer", custom))
        self.assertEqual(prompt_record("reviewer", custom)["source"], "mission")

    def test_every_pack_order_is_in_the_runtime_orders(self):
        for title in ("Best over fastest", "Quality over speed", "cut corners",
                      "explicit final sign-off", "Decision scrutiny",
                      "Sub-agents", "Peer calling", "Mutual respect",
                      "Teamwork", "Task completion"):
            self.assertIn(title, BASE_STANDING_ORDERS)

    def test_roles_are_told_not_to_claim_runs_they_did_not_make(self):
        self.assertIn(HARNESS_NOTE, system_prompt("tester"))
        self.assertIn("Never claim you ran", HARNESS_NOTE)


if __name__ == "__main__":
    unittest.main()
