"""Unit tests for the gate rules. Run: python -m unittest tests.test_gates"""

import unittest

from league_harness.gates import GateError, evaluate_gate, validate_gates


class TestEvaluateGate(unittest.TestCase):
    def test_always_gate(self):
        self.assertEqual(evaluate_gate(None, {}), (True, "gate: always"))
        self.assertEqual(evaluate_gate({"type": "always"}, {}), (True, "gate: always"))

    def test_require_verdict(self):
        gate = {"type": "require_verdict", "verdict": "GO"}
        self.assertTrue(evaluate_gate(gate, {"verdict": "GO"})[0])
        self.assertTrue(evaluate_gate(gate, {"verdict": "go"})[0])  # case-insensitive
        ok, reason = evaluate_gate(gate, {"verdict": "NO-GO"})
        self.assertFalse(ok)
        self.assertIn("NO-GO", reason)

    def test_require_verdict_missing(self):
        ok, reason = evaluate_gate({"type": "require_verdict"}, {})
        self.assertFalse(ok)
        self.assertIn("none", reason)

    def test_require_flag(self):
        gate = {"type": "require_flag", "flag": "tests_passed"}
        self.assertTrue(evaluate_gate(gate, {"tests_passed": True})[0])
        ok, _ = evaluate_gate(gate, {"tests_passed": False})
        self.assertFalse(ok)

    def test_human_gate_validates_prompt(self):
        with self.assertRaises(GateError):
            evaluate_gate({"type": "human"}, {})
        self.assertTrue(evaluate_gate({"type": "human", "prompt": "Approve?"}, {})[0])

    def test_unknown_type(self):
        with self.assertRaises(GateError):
            evaluate_gate({"type": "nonsense"}, {})


class TestValidateGates(unittest.TestCase):
    def test_bounce_to_must_exist(self):
        stages = [{"name": "a", "role": "tester",
                   "gate": {"type": "require_verdict", "bounce_to": "nowhere"}}]
        with self.assertRaises(GateError):
            validate_gates(stages)

    def test_valid_bounce_target_passes(self):
        stages = [
            {"name": "implementer", "role": "implementer"},
            {"name": "test", "role": "tester",
             "gate": {"type": "require_flag", "flag": "tests_passed", "bounce_to": "implementer"}},
        ]
        validate_gates(stages)  # should not raise


if __name__ == "__main__":
    unittest.main()
