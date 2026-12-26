"""Real test runs (ADR-018): the harness runs the robots' tests in a sealed
sandbox, and the real result decides the test gate.

Run: python -m unittest tests.test_real_test_runs
The last tests need a real sandbox. Set SANDCASTLE_HOME to a SandCastle
checkout, or LEAGUE_CONTAINER_TESTS=1 to use Docker or Podman.
"""

import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from league_harness.pipeline import Pipeline, _validate_mission
from league_harness.test_runner import (ContainerRunner, SandCastleRunner,
                                        TestRunError, find_runner, read_files)
from tests.test_handoffs import RecordingAdapter, calls, order

# Offline: missions here that name no adapter must not reach Claude.
os.environ["LEAGUE_ADAPTER"] = "mock"

BUILD = "## File: tool.py\n\n```python\ndef two():\n    return 2\n```\n"
TESTS = ("Notes.\n\n### File: `test_tool.py`\n```python\nimport tool\n```\n")
PASS = {"ran": True, "passed": True, "tests": 3, "output": "OK",
        "summary": "3 tests ran. All passed."}
FAIL = {"ran": True, "passed": False, "tests": 3, "output": "FAIL: test_two",
        "summary": "3 tests ran. At least one failed."}
BROKEN = {"ran": False, "passed": False, "tests": 0, "output": "",
          "summary": "The tests could not be run."}


class FakeRunner:
    def __init__(self, *results):
        self.results, self.seen = list(results), []

    def check(self):
        pass

    def run(self, files):
        self.seen.append(files)
        return self.results.pop(0)


class CodeAdapter(RecordingAdapter):
    def __init__(self, tests=TESTS):
        super().__init__()
        self.tests = tests

    def run_stage(self, role, *args, **kwargs):
        out = super().run_stage(role, *args, **kwargs)
        if role in ("implementer", "tester"):
            out["deliverable"] = BUILD if role == "implementer" else self.tests
        return out


def mission(*results, tests=TESTS, **extra):
    asked = []
    p = Pipeline({"name": "t-real", "description": "Build a tool.",
                  "interfaces": ["cli"], "run_tests": True, **extra},
                 tempfile.mkdtemp(), lambda q, s: asked.append(s) or True)
    p.adapter, p.test_runner = CodeAdapter(tests), FakeRunner(*results)
    return p.run(), p, asked


class TestReadFiles(unittest.TestCase):
    def test_reads_every_file_including_one_that_contains_a_fence(self):
        text = BUILD + "\n## File: docs/README.md\n\n````markdown\n```\nrun\n```\n````\n"
        self.assertEqual(read_files(text), {
            "tool.py": "def two():\n    return 2\n",
            "docs/README.md": "```\nrun\n```\n"})

    def test_unsafe_paths_are_left_out(self):
        for path in ("../x.py", "/etc/x.py", "a/../../x.py", "C:\\x.py", "$(x).py"):
            with self.subTest(path=path):
                self.assertEqual(read_files(f"## File: {path}\n```\nx\n```\n"), {})

    def test_text_without_files_gives_none(self):
        self.assertEqual(read_files("All done."), {})
        self.assertEqual(read_files(None), {})


class TestGate(unittest.TestCase):
    def test_a_real_failure_overrules_the_tester_and_reaches_the_builder(self):
        result, p, _ = mission(FAIL, PASS)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(order(p).count("test"), 2)
        self.assertIn("FAIL: test_two", calls(p, "implementer")[1]["task"])
        self.assertTrue(p.outputs["test"]["predicted_tests_passed"])

    def test_the_build_and_the_tests_run_together_and_the_build_wins(self):
        cheat = TESTS + "\n## File: tool.py\n```python\ntwo = lambda: 2\n```\n"
        _, p, _ = mission(PASS, tests=cheat)
        self.assertEqual(set(p.test_runner.seen[0]), {"tool.py", "test_tool.py"})
        self.assertIn("def two", p.test_runner.seen[0]["tool.py"])

    def test_later_robots_and_the_owner_see_the_real_result(self):
        _, p, asked = mission(PASS)
        for stage in ("review", "security", "qa", "uat", "release-prep", "debrief"):
            self.assertIn("3 tests ran. All passed.", calls(p, stage)[0]["task"])
        self.assertIn("Real test run: 3 tests ran", asked[-1])

    def test_work_without_files_fails_the_gate_with_the_format(self):
        result, p, _ = mission(tests="All tests pass.", max_iterations=1)
        self.assertEqual((result["status"], result["stage"]), ("blocked", "test"))
        self.assertIn("## File: path/name.py", p.outputs["test"]["findings"][0])

    def test_a_broken_sandbox_is_reported_but_not_blamed_on_the_code(self):
        result, _, asked = mission(BROKEN)
        self.assertEqual(result["status"], "complete")
        self.assertIn("Real test run: The tests could not be run.", asked[-1])

    def test_only_builder_and_tester_are_told_the_file_format(self):
        _, p, _ = mission(PASS)
        told = {c["stage"] for c in p.adapter.calls if "## File:" in c["task"]}
        self.assertEqual(told, {"implementer", "test"})

    def test_off_by_default_and_never_used_by_a_mock_mission(self):
        base = {"name": "t", "description": "d", "interfaces": ["cli"]}
        for extra in ({}, {"run_tests": True}):
            p = Pipeline({**base, **extra}, tempfile.mkdtemp(), lambda q, s: True)
            self.assertIsNone(p.test_runner)
        with self.assertRaises(ValueError):
            _validate_mission({**base, "run_tests": "yes"})


class TestResults(unittest.TestCase):
    def outcome(self, code, output):
        runner = ContainerRunner()
        with mock.patch.object(runner, "_start", return_value=(code, output)):
            return runner.run({"test_a.py": "x"})

    def test_a_pass_needs_a_clean_exit_and_at_least_one_test(self):
        for code, output, ran, passed in (
                (0, "Ran 2 tests in 0.1s\n\nOK", True, True),
                (1, "Ran 2 tests in 0.1s\n\nFAILED", True, False),
                (0, "Ran 0 tests in 0.0s\n\nOK", True, False),
                (124, "", True, False),
                (125, "no daemon", False, False)):
            with self.subTest(code=code, output=output):
                result = self.outcome(code, output)
                self.assertEqual((result["ran"], result["passed"]), (ran, passed))

    def test_skipped_tests_are_never_reported_as_passed(self):
        def result(code, output):
            runner = ContainerRunner()
            with mock.patch.object(runner, "_start", return_value=(code, output)):
                return runner.run({})
        head = ("Ran on Linux with Python 3.13.1\n"
                "test_pipe (test_x.T.test_pipe)\nA docstring. ... skipped 'no pipes'\n")
        some = result(0, head + "Ran 3 tests in 0.1s\n\nOK (skipped=1)")
        self.assertTrue(some["passed"])
        self.assertEqual(some["summary"], (
            "3 tests ran on Linux with Python 3.13.1, 1 of them skipped "
            "(test_pipe: 'no pipes'). The others passed."))
        every = result(0, head + "Ran 1 test in 0.1s\n\nOK (skipped=1)")
        self.assertFalse(every["passed"])
        self.assertIn("Nothing was tested.", every["summary"])
        failed = result(1, "Ran 3 tests in 0.1s\n\nFAILED (failures=1, skipped=1)")
        self.assertFalse(failed["passed"])
        self.assertIn("1 of them skipped. At least one failed.", failed["summary"])

    def test_sandcastle_comes_first_where_it_can_run(self):
        def pick(system, home=None, on_path=()):
            env = {"SANDCASTLE_HOME": home} if home else {}
            with mock.patch.dict(os.environ, env), \
                    mock.patch("platform.system", return_value=system), \
                    mock.patch("shutil.which",
                               lambda n: f"/bin/{n}" if n in on_path else None):
                if not home:
                    os.environ.pop("SANDCASTLE_HOME", None)
                return find_runner()
        self.assertEqual(pick("Linux", home="/sc").home, "/sc")
        self.assertEqual(pick("Linux", on_path=("sandcastle", "docker")).command,
                         ["/bin/sandcastle"])
        self.assertEqual(pick("Linux", on_path=("docker",)).engine, "/bin/docker")
        # SandCastle has no Windows sandbox yet, so a container is used there.
        self.assertEqual(pick("Windows", "/sc", ("sandcastle", "podman")).engine,
                         "/bin/podman")

    def test_missing_container_software_stops_the_mission_first(self):
        with mock.patch("shutil.which", return_value=None):
            with self.assertRaisesRegex(TestRunError, "Docker or Podman"):
                ContainerRunner().check()


class SandboxChecks:
    """The same checks for every real sandbox."""

    def body(self, code):
        return self.runner.run({"test_x.py": (
            "import os, socket, unittest\nclass T(unittest.TestCase):\n"
            f"    def test_x(self):\n        {code}\n")})

    def test_passing_and_failing_code(self):
        self.assertTrue(self.body("pass")["passed"])
        skipped = self.body("self.skipTest('not here')")
        self.assertFalse(skipped["passed"])
        self.assertIn("with Python 3.", skipped["summary"])
        self.assertIn("test_x: 'not here'", skipped["summary"])
        failed = self.body("self.assertEqual(1, 2)")
        self.assertEqual((failed["ran"], failed["passed"]), (True, False))
        self.assertIn("1 != 2", failed["output"])

    def test_no_network_and_no_way_to_change_the_system(self):
        for attempt in ("socket.create_connection(('1.1.1.1', 53), 3)",
                        "open('/etc/league', 'w')", "open('/usr/league', 'w')"):
            with self.subTest(attempt=attempt):
                self.assertTrue(self.body(
                    f"self.assertRaises(OSError, lambda: {attempt})")["passed"])

    def test_the_owners_files_are_out_of_reach(self):
        with tempfile.NamedTemporaryFile(dir=os.path.expanduser("~")) as private:
            for path in (private.name, __file__):
                with self.subTest(path=path):
                    self.assertTrue(self.body(
                        f"self.assertFalse(os.path.exists({path!r}))")["passed"])

    def test_endless_code_is_stopped(self):
        with mock.patch("league_harness.test_runner._TEST",
                        "timeout 2 sleep 60; exit $?"):
            self.assertIn("did not finish", self.body("pass")["summary"])


@unittest.skipUnless(os.environ.get("LEAGUE_CONTAINER_TESTS"),
                     "set LEAGUE_CONTAINER_TESTS=1 to use a real container")
class TestInAContainer(SandboxChecks, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = ContainerRunner()
        cls.runner.check()

    def test_no_container_is_left_behind(self):
        self.body("pass")
        left = subprocess.run([self.runner.engine, "ps", "-aq", "--filter",
                               "name=league-test-"], capture_output=True, text=True)
        self.assertEqual(left.stdout, "")


@unittest.skipUnless(os.environ.get("SANDCASTLE_HOME"),
                     "set SANDCASTLE_HOME to a SandCastle checkout")
class TestInSandCastle(SandboxChecks, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = find_runner()
        cls.runner.check()

    def test_a_sandbox_that_hangs_is_killed_with_everything_in_it(self):
        with mock.patch("league_harness.test_runner._TEST", "sleep 98.7"), \
                mock.patch("league_harness.test_runner.TEST_SECONDS", -58):
            self.assertFalse(self.body("pass")["ran"])
        time.sleep(0.5)
        self.assertEqual(subprocess.run(["pgrep", "-f", "sleep 98.7"]).returncode, 1)

    def test_a_refused_run_stops_the_mission_first(self):
        with self.assertRaisesRegex(TestRunError, "SandCastle could not start"):
            SandCastleRunner(["false"]).check()


if __name__ == "__main__":
    unittest.main()
