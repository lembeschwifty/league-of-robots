"""ADR-012 capability negotiation and explicit degraded modes: tests.

Covers: the negotiated capability record (validation, env override), the
JSON bounce-back retry (success, double-failure degraded), context
chunking (chunk-once-then-drop, honest markers, budget respected), and
the capabilities record leading the paper trail.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from league_harness.adapters import AdapterError, StageAdapter, build_adapter
from league_harness.model_ports import (DEFAULT_CONTEXT_CHARS, MIN_CONTEXT_CHARS,
                                         context_chars, negotiate)
from league_harness.pipeline import Pipeline

# Offline: missions here that name no adapter must not reach Claude.
os.environ["LEAGUE_ADAPTER"] = "mock"


class FakePort:
    """Scripted transport: returns queued replies, records every prompt."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def complete(self, system_prompt, user_msg, model=None):
        self.prompts.append(user_msg)
        text, self.replies = self.replies[0], self.replies[1:]
        return text, {"input_tokens": 11, "output_tokens": 7, "model": "fake"}


def good_reply():
    return ('{"summary": "ok", "verdict": "GO", "passed": true, "findings": [],'
            ' "decisions": [], "challenges": [], "artifacts": []}')


class TestNegotiate(unittest.TestCase):
    def test_record_shape_and_defaults(self):
        caps = negotiate("mock")
        self.assertEqual(caps["adapter"], "mock")
        self.assertEqual(caps["json"], "prompt")
        self.assertEqual(caps["context_chars"], DEFAULT_CONTEXT_CHARS)
        self.assertIn(caps["streaming"], (True, False))
        self.assertGreaterEqual(caps["max_output_chars"], 1000)

    def test_env_override_of_context_budget(self):
        with mock.patch.dict(os.environ, {"LEAGUE_CONTEXT_CHARS": "12345"}):
            self.assertEqual(context_chars(), 12345)
            self.assertEqual(negotiate("mock")["context_chars"], 12345)

    def test_below_minimum_budget_fails_fast(self):
        with mock.patch.dict(os.environ, {"LEAGUE_CONTEXT_CHARS": "100"}):
            with self.assertRaises(AdapterError) as ctx:
                negotiate("mock")
            self.assertIn("minimum viable prompt", str(ctx.exception))

    def test_unknown_adapter_rejected(self):
        with self.assertRaises(AdapterError):
            negotiate("nope")

    def test_build_adapter_negotiates_and_attaches(self):
        # ollama: no key required, localhost default, registry-validated.
        with mock.patch.dict(os.environ, {"OLLAMA_URL": "http://localhost:11434",
                                          "OLLAMA_MODEL": "llama3"}):
            adapter = build_adapter({"adapter": "ollama"})
        self.assertEqual(adapter.capabilities["adapter"], "ollama")
        mock_adapter = build_adapter({"adapter": "mock"})
        self.assertEqual(mock_adapter.capabilities["adapter"], "mock")


class TestJsonBounceBack(unittest.TestCase):
    def _stage(self, port):
        adapter = StageAdapter(port)
        return adapter.run_stage(
            "architect", "sys", "design it",
            {"mission": "m", "outputs": {}}, "architect")

    def test_invalid_then_valid_retries_once_and_marks_bounce(self):
        port = FakePort(["not json at all {", good_reply()])
        out = self._stage(port)
        self.assertNotIn("parse_error", out)
        self.assertEqual(out["verdict"], "GO")
        self.assertTrue(out["json_bounced"])
        self.assertFalse(out.get("degraded", False))
        # The retry carried the FULL original prompt plus the rejection.
        self.assertEqual(len(port.prompts), 2)
        self.assertIn("NOT valid JSON", port.prompts[1])
        self.assertIn("not json at all", port.prompts[1])
        # Honest metering: both calls summed.
        self.assertEqual(out["usage"]["input_tokens"], 22)
        self.assertEqual(out["usage"]["output_tokens"], 14)

    def test_double_failure_keeps_fallback_marked_degraded(self):
        port = FakePort(["still not json", "also not json"])
        out = self._stage(port)
        self.assertIn("parse_error", out)
        self.assertTrue(out.get("degraded"))
        self.assertFalse(out.get("json_bounced", False))
        self.assertEqual(len(port.prompts), 2)

    def test_valid_first_try_no_bounce(self):
        port = FakePort([good_reply()])
        out = self._stage(port)
        self.assertEqual(out["verdict"], "GO")
        self.assertFalse(out.get("json_bounced", False))
        self.assertEqual(len(port.prompts), 1)


class TestContextChunking(unittest.TestCase):
    def _stage(self, port, outputs, task="do the thing"):
        adapter = StageAdapter(port)
        return adapter.run_stage(
            "implementer", "sys", task,
            {"mission": "m", "outputs": outputs}, "implementer")

    def test_chunk_before_drop_and_budget_respected(self):
        outputs = {
            "stage_a": {"summary": "a" * 3000},
            "stage_b": {"summary": "b" * 3000},
            "recent": {"summary": "keep me", "verdict": "GO"},
        }
        port = FakePort([good_reply()])
        # Budget: minimum viable (4000) so the furniture fits; the 6000+
        # chars of context cannot, forcing the degraded mode.
        with mock.patch.dict(os.environ, {"LEAGUE_CONTEXT_CHARS": "4000"}):
            out = self._stage(port, outputs)
        self.assertTrue(out["context_degraded"])
        actions = out["context_actions"]
        # The biggest oversized entries were chunked (once), not dropped
        # wholesale; still-oversized chunked entries then drop honestly.
        self.assertIn("chunked stage_a", actions)
        self.assertIn("chunked stage_b", actions)
        # Whatever survived fits the negotiated budget.
        self.assertLessEqual(len(port.prompts[0]), 4000)
        # The chunk marker is honest about what was cut.
        self.assertIn("[...context chunked", port.prompts[0])

    def test_oldest_dropped_when_nothing_chunkable(self):
        outputs = {}
        for i in range(20):
            outputs[f"s_{i:02d}"] = {"summary": f"entry {i} " * 30}  # ~240 chars
        port = FakePort([good_reply()])
        with mock.patch.dict(os.environ, {"LEAGUE_CONTEXT_CHARS": "4200"}):
            out = self._stage(port, outputs)
        self.assertTrue(out["context_degraded"])
        self.assertTrue(any(a.startswith("dropped") for a in out["context_actions"]))
        self.assertLessEqual(len(port.prompts[0]), 4200)

    def test_under_budget_no_degradation(self):
        outputs = {"recent": {"summary": "small"}}
        port = FakePort([good_reply()])
        out = self._stage(port, outputs)
        self.assertFalse(out.get("context_degraded", False))
        self.assertNotIn("context_actions", out)


class TestCapabilitiesInPaperTrail(unittest.TestCase):
    def test_capabilities_record_leads_stages_jsonl(self):
        mission = {"name": "caps-trail", "description": "d",
                   "interfaces": ["cli"], "profile": "lite"}
        tmp = tempfile.mkdtemp()
        Pipeline(mission, tmp, lambda q, s: False).run()  # blocks at 1st gate
        lines = (Path(tmp) / "stages.jsonl").read_text().strip().splitlines()
        first = json.loads(lines[0])
        self.assertEqual(first["stage"], "capabilities")
        self.assertEqual(first["role"], "orchestrator")
        self.assertIn("context_chars", first["capabilities"])
        self.assertGreaterEqual(first["capabilities"]["context_chars"],
                                 MIN_CONTEXT_CHARS)


if __name__ == "__main__":
    unittest.main()
