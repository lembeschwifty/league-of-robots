"""Design panel tests (ADR-020): models from other providers review a design.

Run: python -m unittest tests.test_design_panel
"""

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from league_harness import backups, cli, design_panel
from league_harness.adapters import AdapterError
from league_harness.model_ports import OutOfCredit
from league_harness.pipeline import Pipeline, load_mission

EXAMPLE = Path(__file__).parent.parent / "examples/missions/design-panel-mission.json"
STAGES = [
    {"name": "architect", "role": "architect"},
    {"name": "signoff", "role": "owner", "gate": {"type": "human", "prompt": "OK?"}},
    {"name": "implementer", "role": "implementer"},
    {"name": "qa", "role": "qa",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "architect"}},
    {"name": "high-council", "role": "council"},
]


def reply(**fields):
    return {"summary": "s", "verdict": "GO", "passed": True, "tests_passed": True,
            "findings": [], "decisions": [], "challenges": [], "artifacts": [],
            "deliverable": "", **fields}


class Fake:
    """An adapter that records its calls and answers from a function."""

    def __init__(self, name, answer):
        self.name, self.answer, self.calls = name, answer, []

    def run_stage(self, **call):
        self.calls.append(call)
        out = self.answer(call)
        out.setdefault("usage", {"input_tokens": 10, "output_tokens": 1,
                                 "model": self.name})
        return out


def lead(call):
    if call["stage"] == "architect":
        text = "FINAL DESIGN" if "Reviewers" in call["task"] else "DRAFT DESIGN"
        return reply(deliverable=text)
    return reply()


class PanelFixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.seen = []

    def run_panel(self, reviewers, lead_answer=lead, resume=False,
                  backups=None, **mission):
        """Run with a fake lead and one fake per reviewer: {adapter: answer}."""
        self.lead = Fake("lead", lead_answer)
        self.fakes = {n: Fake(n, a) for n, a in reviewers.items()}
        self.fakes.update({n: Fake(n, a) for n, a in (backups or {}).items()})
        spec = {"name": "panel", "description": "d", "stages": STAGES,
                "adapter": "lead", "design_panel": {
                    "reviewers": [{"adapter": n} for n in reviewers],
                    "stages": ["architect"]}, **mission}

        def build(config):
            name = config["adapter"]
            if name != "lead" and name not in self.fakes:
                raise AdapterError(f"{name} needs a key")
            return self.fakes.get(name, self.lead)

        def sign(question, summary):
            self.seen.append(summary)
            return True

        with mock.patch("league_harness.pipeline.build_adapter", build), \
                mock.patch("league_harness.backups.build_adapter", build), \
                mock.patch("league_harness.design_panel.build_adapter", build):
            p = Pipeline(spec, self.dir.name, sign, resume=resume)
        p.result = p.run()
        return p

    def recorded(self, p):
        return [s["stage"] for s in p.state.meta["stages"]]


class TestReviewRound(PanelFixture):
    def test_draft_reviews_and_final_version(self):
        p = self.run_panel({
            "openai": lambda c: reply(findings=["No error for a missing file"]),
            "mistral": lambda c: reply(findings=["Two commands do the same"])})
        self.assertEqual(p.outputs["architect"]["deliverable"], "FINAL DESIGN")
        for fake in self.fakes.values():
            self.assertEqual(len(fake.calls), 1)
            call = fake.calls[0]
            self.assertEqual(call["context"]["outputs"]["draft"]["deliverable"],
                             "DRAFT DESIGN")
            self.assertIn("Mission brief: d", call["task"])
        # Independent: nobody reads another reviewer's findings.
        self.assertNotIn("Two commands", json.dumps(self.fakes["openai"].calls))
        revision = self.lead.calls[1]
        for text in ("No error for a missing file", "Two commands do the same",
                     '"openai"', '"mistral"', "Mission brief: d"):
            self.assertIn(text, revision["task"])
        self.assertEqual(revision["context"]["outputs"]["draft"]["deliverable"],
                         "DRAFT DESIGN")

    def test_later_robots_get_the_final_design_without_the_panel_record(self):
        self.run_panel({"openai": lambda c: reply(findings=["x"])})
        build = next(c for c in self.lead.calls if c["stage"] == "implementer")
        design = build["context"]["outputs"]["architect"]
        self.assertEqual(design["deliverable"], "FINAL DESIGN")
        self.assertNotIn("design_review", design)
        # Only a test step can say this; elsewhere it reads as a test result.
        self.assertNotIn("tests_passed", design)
        self.assertNotIn("tests_passed", self.fakes["openai"].calls[0][
            "context"]["outputs"]["draft"])

    def test_no_findings_saves_the_revision_call(self):
        p = self.run_panel({"openai": lambda c: reply()})
        self.assertEqual(
            [c["stage"] for c in self.lead.calls].count("architect"), 1)
        self.assertEqual(p.outputs["architect"]["deliverable"], "DRAFT DESIGN")
        self.assertIn("nothing to change", self.seen[0])

    def test_reviewers_run_at_the_same_time(self):
        barrier = threading.Barrier(2, timeout=5)

        def wait(call):
            barrier.wait()
            return reply()
        p = self.run_panel({"openai": wait, "mistral": wait})
        self.assertEqual(p.result["status"], "complete")

    def test_a_replay_does_not_pay_for_the_panel_again(self):
        verdicts = iter(["NO-GO", "GO"])

        def answer(call):
            if call["stage"] == "qa":
                return reply(verdict=next(verdicts))
            return lead(call)
        p = self.run_panel({"openai": lambda c: reply(findings=["x"])}, answer)
        self.assertEqual(p.result["status"], "complete")
        self.assertEqual(len(self.fakes["openai"].calls), 1)


class TestFailures(PanelFixture):
    def fail(self, call):
        raise AdapterError("HTTP 402: no credit")

    def test_one_silent_reviewer_does_not_stop_the_others(self):
        p = self.run_panel({"openai": self.fail,
                            "mistral": lambda c: reply(findings=["x"])})
        self.assertEqual(p.outputs["architect"]["deliverable"], "FINAL DESIGN")
        self.assertNotIn("402", self.lead.calls[1]["task"])
        self.assertIn("openai: no answer, HTTP 402: no credit; "
                      "mistral: 1 finding)", self.seen[0])

    def test_the_owner_sees_that_no_review_arrived(self):
        p = self.run_panel({"openai": self.fail})
        self.assertEqual(p.outputs["architect"]["deliverable"], "DRAFT DESIGN")
        self.assertIn("unreviewed draft", self.seen[0])

    def test_a_failed_revision_keeps_the_draft_and_the_open_findings(self):
        def answer(call):
            if "Reviewers" in call["task"]:
                raise AdapterError("cut off")
            return lead(call)
        p = self.run_panel({"openai": lambda c: reply(findings=["x"])}, answer)
        out = p.outputs["architect"]
        self.assertEqual(out["deliverable"], "DRAFT DESIGN")
        self.assertEqual(out["findings"], ["Open, from openai: x"])
        self.assertIn("still open", self.seen[0])

    def test_a_revision_without_a_design_does_not_replace_the_draft(self):
        def answer(call):
            return reply() if "Reviewers" in call["task"] else lead(call)
        p = self.run_panel({"openai": lambda c: reply(findings=["x"])}, answer)
        self.assertEqual(p.outputs["architect"]["deliverable"], "DRAFT DESIGN")

    def test_a_failed_draft_is_not_sent_for_review(self):
        self.run_panel({"openai": lambda c: reply()}, self.fail)
        self.assertEqual(self.fakes["openai"].calls, [])


def broke(call):
    raise OutOfCredit("HTTP 402: add credit")


def busy(call):
    raise AdapterError("HTTP 503: busy")


class TestReviewerOutOfCredit(PanelFixture):
    def test_the_first_backup_steps_in_once_for_everyone(self):
        p = self.run_panel({"openai": broke, "google": broke}, backups={
            "mistral": lambda c: reply(findings=["x"]), "deepseek": lead})
        self.assertEqual(p.outputs["architect"]["deliverable"], "FINAL DESIGN")
        self.assertEqual(len(self.fakes["mistral"].calls), 1)
        self.assertEqual(self.fakes["deepseek"].calls, [])
        self.assertIn("(openai: out of credit; google: out of credit; "
                      "mistral, for openai and google: 1 finding)", self.seen[0])
        self.assertIn("architect/review by mistral, for openai and google",
                      self.recorded(p))

    def test_the_next_backup_steps_in_when_the_first_fails(self):
        for failure in (broke, busy):
            with self.subTest(failure=failure):
                self.seen = []
                self.run_panel({"openai": broke}, backups={
                    "mistral": failure, "deepseek": lambda c: reply()})
                self.assertIn("mistral, for openai: ", self.seen[0])
                self.assertIn("deepseek, for openai: 0 findings", self.seen[0])

    def test_a_backup_that_already_reviews_is_not_asked_twice(self):
        self.run_panel({"openai": broke, "mistral": lambda c: reply()},
                       backups={"deepseek": lambda c: reply()})
        self.assertEqual(len(self.fakes["mistral"].calls), 1)
        self.assertEqual(self.fakes["deepseek"].calls, [])
        self.run_panel({"openai": broke, "mistral": broke},
                       backups={"deepseek": lambda c: reply()})
        self.assertEqual(len(self.fakes["mistral"].calls), 1)
        self.assertEqual(len(self.fakes["deepseek"].calls), 1)

    def test_the_others_carry_on_when_no_backup_can(self):
        p = self.run_panel({"openai": broke,
                            "google": lambda c: reply(findings=["x"])},
                           backups={"mistral": broke})
        self.assertEqual(p.outputs["architect"]["deliverable"], "FINAL DESIGN")
        self.assertIn("mistral, for openai: out of credit", self.seen[0])

    def test_other_failures_do_not_call_a_backup(self):
        self.run_panel({"openai": busy}, backups={"mistral": lambda c: reply()})
        self.assertEqual(self.fakes["mistral"].calls, [])


class TestRobotsOutOfCredit(PanelFixture):
    """The robots' own work moves to a backup as well (ADR-021)."""

    def test_the_first_backup_does_the_work_and_the_owner_sees_it(self):
        p = self.run_panel({"google": lambda c: reply()}, broke, model="lead-model",
                           backups={"mistral": lead, "deepseek": lead})
        self.assertEqual(p.result["status"], "complete")
        self.assertEqual(self.fakes["deepseek"].calls, [])
        self.assertIn("Done by mistral, because lead is out of credit.", self.seen[0])
        # The mission's model belongs to its own adapter, not to the backup.
        self.assertIsNone(self.fakes["mistral"].calls[0]["model"])
        build = next(c for c in self.fakes["mistral"].calls
                     if c["stage"] == "implementer")
        self.assertNotIn("stand_in", build["context"]["outputs"]["architect"])

    def test_the_last_backup_takes_over_when_the_first_fails(self):
        for failure in (broke, busy):
            with self.subTest(failure=failure):
                p = self.run_panel({"google": lambda c: reply()}, broke,
                                   backups={"mistral": failure, "deepseek": lead})
                self.assertEqual(p.result["status"], "complete")
                self.assertEqual(p.outputs["qa"]["stand_in"]["by"], "deepseek")

    def test_the_missions_own_model_returns_once_it_has_credit(self):
        answers = iter([broke])
        p = self.run_panel({"google": lambda c: reply()},
                           lambda c: next(answers, lead)(c),
                           backups={"mistral": lead})
        self.assertEqual(len(self.fakes["mistral"].calls), 1)
        self.assertNotIn("stand_in", p.outputs["implementer"])

    def test_other_failures_stay_with_the_missions_own_model(self):
        self.run_panel({"google": lambda c: reply()}, busy,
                       backups={"mistral": lead})
        self.assertEqual(self.fakes["mistral"].calls, [])

    def test_the_reason_is_clear_when_no_backup_can(self):
        p = self.run_panel({"google": lambda c: reply()}, broke,
                           backups={"mistral": broke})
        self.assertNotEqual(p.result["status"], "complete")
        self.assertIn("No backup could take over (mistral: out of credit; "
                      "deepseek: not set up)", p.outputs["qa"]["summary"])

    def test_bad_backups_are_rejected(self):
        for chosen in ("mistral", None, [{"adapter": "nobody"}],
                       [{"adapter": "mock"}], [{"adapter": "openai", "model": ""}]):
            with self.subTest(chosen=chosen), self.assertRaises(ValueError):
                backups.validate({"backups": chosen})
        backups.validate({"backups": []})
        self.assertEqual(backups.build({"backups": []}, "anthropic"), [])

    def test_the_offline_demo_has_no_backups(self):
        self.assertEqual(backups.build({}, "mock"), [])


class TestPaperTrail(PanelFixture):
    def test_every_step_is_recorded_and_counted_once(self):
        p = self.run_panel({"openai": lambda c: reply(findings=["x"])})
        self.assertEqual(self.recorded(p)[:3], [
            "architect/draft", "architect/review by openai", "architect"])
        # 3 design calls, then signoff, implementer, qa and high-council.
        self.assertEqual(p.state.cost_summary()["llm_calls"], 7)
        self.assertEqual(p.state.cost_summary()["input_tokens"], 70)

    def test_a_kept_draft_is_not_counted_twice(self):
        p = self.run_panel({"openai": lambda c: reply()})
        self.assertEqual(p.state.cost_summary()["llm_calls"], 6)

    def test_resume_keeps_the_design_and_its_cost(self):
        answers = {"openai": lambda c: reply(findings=["x"])}
        self.run_panel(answers)
        p = self.run_panel(answers, resume=True)
        self.assertEqual(self.fakes["openai"].calls, [])
        self.assertEqual(p.outputs["architect"]["deliverable"], "FINAL DESIGN")
        self.assertEqual(p.state.cost_summary()["input_tokens"], 70)
        self.assertEqual(p.state.cost_summary()["llm_calls"], 4)

    def test_harness_notes_reach_the_owner_and_the_council(self):
        self.run_panel({"openai": lambda c: reply(
            harness_notes=["The brief never says who the users are"])})
        note = "openai: The brief never says who the users are"
        text = (Path(self.dir.name) / "harness-notes.md").read_text(encoding="utf-8")
        self.assertIn(note, text)
        council = next(c for c in self.lead.calls if c["stage"] == "high-council")
        self.assertIn(note, council["task"])
        self.assertIn("architect, review by openai: openai, 10/1", council["task"])


class TestSpec(unittest.TestCase):
    def check(self, panel):
        design_panel.validate(panel, STAGES)

    def test_bad_panels_are_rejected(self):
        good = {"adapter": "openai"}
        for panel in ([], {}, {"reviewers": []}, {"reviewers": [good], "judge": 1},
                      {"reviewers": [{"adapter": "nobody"}]},
                      {"reviewers": [{"adapter": "openai", "model": ""}]},
                      {"reviewers": [{"adapter": "openai", "api_key": "k"}]},
                      {"reviewers": [good, good]},
                      {"reviewers": [good], "stages": ["missing"]},
                      {"reviewers": [good], "stages": ["qa"]},
                      {"reviewers": [good], "stages": ["signoff"]}):
            with self.subTest(panel=panel), self.assertRaises(ValueError):
                self.check(panel)

    def test_one_provider_can_give_two_models(self):
        self.check({"reviewers": [{"adapter": "openrouter", "model": "a/b"},
                                  {"adapter": "openrouter", "model": "c/d"}]})

    def test_a_mission_without_design_steps_needs_named_stages(self):
        with self.assertRaises(ValueError):
            design_panel.validate({"reviewers": [{"adapter": "openai"}]},
                                  [{"name": "build", "role": "implementer"}])

    def test_example_mission_is_valid(self):
        load_mission(str(EXAMPLE))


class TestKeysAndDemo(unittest.TestCase):
    def run_cli(self, *args, **env):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, env, clear=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["run", str(EXAMPLE), "--auto-approve",
                             "--out", tmp, *args])
        return code, out.getvalue(), err.getvalue()

    def test_the_demo_needs_no_key_for_any_reviewer(self):
        code, out, _ = self.run_cli("--adapter", "mock")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("design reviewer: mock"), 4)

    def test_a_missing_reviewer_key_stops_before_the_first_call(self):
        code, _, err = self.run_cli(ANTHROPIC_API_KEY="k", OPENAI_API_KEY="k")
        self.assertEqual(code, 2)
        self.assertIn("MISTRAL_API_KEY", err)


if __name__ == "__main__":
    unittest.main()
