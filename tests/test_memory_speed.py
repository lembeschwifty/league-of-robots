"""Tests for the memory and latency work (ADR-011).

Run: python -m unittest tests.test_memory_speed

Covers: streaming transports (SSE and NDJSON) against a local stub server,
the local pre-flight probe, parallel stage groups (concurrent run, merged
gate failure, config validation), curated/compact stage context, the
verdict-role contract variant, and the incremental stages.jsonl paper
trail with its resume fallback.
"""

import json
import os
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from league_harness.adapters import (OUTPUT_CONTRACT, OUTPUT_CONTRACT_VERDICT,
                                      StageAdapter, build_adapter)
from league_harness.model_ports import AdapterError, build_port
from league_harness.pipeline import Pipeline

# Offline: missions here that name no adapter must not reach Claude.
os.environ["LEAGUE_ADAPTER"] = "mock"


def ok_json(summary="ok", verdict="GO"):
    return json.dumps({"summary": summary, "verdict": verdict, "passed": True,
                       "tests_passed": True, "findings": [], "decisions": [],
                       "challenges": [], "artifacts": []})


class StreamRecordingHandler(BaseHTTPRequestHandler):
    """Records the request body; replies with a scripted streaming payload."""
    bodies: list[dict] = []
    reply: list[bytes] = []  # raw bytes written verbatim (SSE or NDJSON)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        StreamRecordingHandler.bodies.append(
            json.loads(self.rfile.read(length) or b"{}"))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(b"".join(self.reply))))
        self.end_headers()
        for chunk in self.reply:
            self.wfile.write(chunk)

    def log_message(self, *args):
        pass


class StreamStub:
    def __init__(self, reply_lines: list[dict], sse: bool):
        StreamRecordingHandler.bodies = []
        StreamRecordingHandler.reply = []
        for obj in reply_lines:
            if sse:
                StreamRecordingHandler.reply.append(
                    b"data: " + json.dumps(obj).encode() + b"\n\n")
            else:
                StreamRecordingHandler.reply.append(
                    json.dumps(obj).encode() + b"\n")
        if sse:
            StreamRecordingHandler.reply.append(b"data: [DONE]\n\n")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), StreamRecordingHandler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class EnvFixture(unittest.TestCase):
    """Isolated env per test, streaming restored to its default (on)."""

    VARS = ["LEAGUE_STREAM", "LEAGUE_MAX_OUTPUT_CHARS",
            "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL",
            "OLLAMA_URL", "OLLAMA_MODEL", "OPENCLAW_URL", "OPENCLAW_TOKEN",
            "MISTRAL_BASE_URL", "MISTRAL_API_KEY", "MISTRAL_AGENT_ID"]

    def setUp(self):
        self.saved = {v: os.environ.pop(v, None) for v in self.VARS}

    def tearDown(self):
        for v, val in self.saved.items():
            if val is None:
                os.environ.pop(v, None)
            else:
                os.environ[v] = val


class TestStreamingOpenAICompat(EnvFixture):
    def test_sse_chunks_assemble_text_and_usage(self):
        stub = StreamStub([
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "{\"sum"}}]},
            {"choices": [{"delta": {"content": "mary\": \"streamed ok\"}"}}]},
            {"choices": [{"delta": {}}],
             "usage": {"prompt_tokens": 11, "completion_tokens": 7}},
        ], sse=True)
        self.addCleanup(stub.close)
        os.environ["OPENAI_BASE_URL"] = stub.url
        os.environ["OPENAI_MODEL"] = "test-model"
        port = build_port("openai-compat")
        text, usage = port.complete("sys", "user")
        self.assertEqual(text, '{"summary": "streamed ok"}')
        self.assertEqual(usage["input_tokens"], 11)
        self.assertEqual(usage["output_tokens"], 7)
        self.assertEqual(usage["model"], "test-model")
        body = StreamRecordingHandler.bodies[0]
        self.assertTrue(body.get("stream"), "streaming request must set stream:true")

    def test_reasoning_chunks_are_dropped_and_text_spacing_kept(self):
        def think(t):
            return {"choices": [{"delta": {"content": [
                {"type": "thinking", "thinking": [{"type": "text", "text": t}]}]}}]}
        stub = StreamStub([
            think("Let me check"),
            think(" the build."),
            {"choices": [{"delta": {"content": [
                {"type": "text", "text": "{\"summary\": \"all "}]}}]},
            {"choices": [{"delta": {"content": "good\"}"}}],
             "usage": {"prompt_tokens": 5, "completion_tokens": 9}},
        ], sse=True)
        self.addCleanup(stub.close)
        os.environ["MISTRAL_BASE_URL"] = stub.url
        os.environ["MISTRAL_API_KEY"] = "sk-test"
        text, usage = build_port("mistral").complete("sys", "user")
        self.assertEqual(text, '{"summary": "all good"}')
        self.assertEqual(usage["output_tokens"], 9)


class TestStreamingMistralAgents(EnvFixture):
    """The Agents API streams the same SSE choices-delta format as chat
    completions (the SDK's stream_agents call), with agent_id in the body."""

    def test_agents_completions_sse_stream(self):
        stub = StreamStub([
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "{\"summary\": \"ag streamed\"}"}}]},
            {"choices": [{"delta": {}}],
             "usage": {"prompt_tokens": 4, "completion_tokens": 6}},
        ], sse=True)
        self.addCleanup(stub.close)
        os.environ["MISTRAL_BASE_URL"] = stub.url
        os.environ["MISTRAL_API_KEY"] = "sk-test"
        os.environ["MISTRAL_AGENT_ID"] = "ag-9"
        port = build_port("mistral-agents")
        text, usage = port.complete("sys", "user")
        self.assertEqual(text, '{"summary": "ag streamed"}')
        self.assertEqual(usage["input_tokens"], 4)
        self.assertEqual(usage["output_tokens"], 6)
        self.assertEqual(usage["model"], "ag-9")
        body = StreamRecordingHandler.bodies[0]
        self.assertEqual(body["agent_id"], "ag-9")
        self.assertNotIn("model", body)
        self.assertTrue(body.get("stream"))


class TestStreamingOllama(EnvFixture):
    def test_ndjson_chunks_assemble_text_and_usage(self):
        stub = StreamStub([
            {"message": {"content": "{\"summary\":"}},
            {"message": {"content": " \"ollama streamed\"}"}},
            {"done": True, "prompt_eval_count": 5, "eval_count": 9},
        ], sse=False)
        self.addCleanup(stub.close)
        os.environ["OLLAMA_URL"] = stub.url
        os.environ["OLLAMA_MODEL"] = "llama3"
        port = build_port("ollama")
        text, usage = port.complete("sys", "user")
        self.assertEqual(text, '{"summary": "ollama streamed"}')
        self.assertEqual(usage["input_tokens"], 5)
        self.assertEqual(usage["output_tokens"], 9)


class TestOutputCap(EnvFixture):
    def test_max_output_chars_stops_reading(self):
        os.environ["LEAGUE_MAX_OUTPUT_CHARS"] = "1000"
        chunks = [{"choices": [{"delta": {"content": "x" * 400}}]}
                  for _ in range(10)]
        stub = StreamStub(chunks, sse=True)
        self.addCleanup(stub.close)
        os.environ["OPENAI_BASE_URL"] = stub.url
        os.environ["OPENAI_MODEL"] = "test-model"
        port = build_port("openai-compat")
        text, _usage = port.complete("sys", "user")
        self.assertLessEqual(len(text), 1600)  # capped near the limit, not 4000


class TestLocalPreflight(EnvFixture):
    def _dead_port(self) -> str:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return f"http://127.0.0.1:{port}"

    def test_silent_local_endpoint_fails_fast_with_clear_message(self):
        os.environ["OLLAMA_URL"] = self._dead_port()
        os.environ["OLLAMA_MODEL"] = "llama3"
        port = build_port("ollama")
        started = time.monotonic()
        with self.assertRaises(AdapterError) as ctx:
            port.complete("sys", "user")
        elapsed = time.monotonic() - started
        self.assertIn("not answering", str(ctx.exception))
        # The whole point of the pre-flight (ADR-011): failure in seconds,
        # not the 30s timeout x 5 retries the transport would otherwise burn.
        self.assertLess(elapsed, 15.0)


class TestParallelGroups(unittest.TestCase):
    def _mission(self, **overrides):
        mission = {
            "name": "t-parallel", "description": "test parallel groups",
            "interfaces": ["cli"],
            "stages": [
                {"name": "impl", "role": "implementer",
                 "gate": {"type": "always"}},
                {"name": "rev", "role": "reviewer", "parallel_group": "audit",
                 "gate": {"type": "require_verdict", "verdict": "GO",
                          "bounce_to": "impl"}},
                {"name": "sec", "role": "security", "parallel_group": "audit",
                 "gate": {"type": "require_verdict", "verdict": "GO",
                          "bounce_to": "impl"}},
            ],
            "simulate_failures": overrides.get("simulate_failures", []),
        }
        return mission

    def test_group_failure_bounces_with_merged_feedback_then_recovers(self):
        mission = self._mission(
            simulate_failures=[{"stage": "sec", "times": 1}])
        tmp = tempfile.mkdtemp()
        result = Pipeline(mission, tmp, lambda q, s: True).run()
        self.assertEqual(result["status"], "complete")
        stages = json.loads((Path(tmp) / "stages.json").read_text())["stages"]
        recorded = [e["stage"] for e in stages]
        self.assertIn("rev", recorded)
        self.assertIn("sec", recorded)
        # The failed group round is recorded too (sec NO-GO once, then GO).
        sec_verdicts = [e["output"]["verdict"] for e in stages
                        if e["stage"] == "sec"]
        self.assertEqual(sec_verdicts, ["NO-GO", "GO"])

    def test_group_must_not_contain_human_gates(self):
        mission = self._mission()
        mission["stages"][2]["gate"] = {"type": "human", "prompt": "approve?"}
        with self.assertRaises(ValueError) as ctx:
            Pipeline(mission, tempfile.mkdtemp(), lambda q, s: True)
        self.assertIn("human gate", str(ctx.exception))

    def test_singleton_group_is_rejected(self):
        mission = self._mission()
        del mission["stages"][1]["parallel_group"]  # sec alone in the group
        with self.assertRaises(ValueError) as ctx:
            Pipeline(mission, tempfile.mkdtemp(), lambda q, s: True)
        self.assertIn("single member", str(ctx.exception))

    def test_divergent_bounce_targets_are_rejected(self):
        mission = self._mission()
        mission["stages"][1]["gate"]["bounce_to"] = "rev"
        with self.assertRaises(ValueError) as ctx:
            Pipeline(mission, tempfile.mkdtemp(), lambda q, s: True)
        self.assertIn("different", str(ctx.exception))


class TestCuratedContext(unittest.TestCase):
    def _pipeline(self, mission=None):
        mission = mission or {"name": "t-ctx", "description": "d"}
        return Pipeline(mission, tempfile.mkdtemp(), lambda q, s: True)

    def test_recent_output_drops_paper_trail_and_metering_fields(self):
        p = self._pipeline()
        p.outputs = {
            "implementer": {
                "summary": "built it", "verdict": "GO",
                "decisions": [{"id": "A1"}], "challenges": [{"q": "why?"}],
                "usage": {"input_tokens": 9, "output_tokens": 9, "model": "m"},
            },
        }
        trimmed = p._trimmed_context()
        recent = trimmed["implementer"]
        self.assertNotIn("decisions", recent)
        self.assertNotIn("challenges", recent)
        self.assertNotIn("usage", recent)
        self.assertEqual(recent["summary"], "built it")

    def test_strings_clamped_and_lists_capped_before_serialization(self):
        p = self._pipeline()
        p.outputs = {
            "tester": {"summary": "s" * 1000, "findings": ["f" * 8000] * 30},
        }
        trimmed = p._trimmed_context()
        self.assertLessEqual(len(trimmed["tester"]["summary"]), 4000)
        self.assertLessEqual(len(trimmed["tester"]["findings"]), 26)  # 25 and a note
        self.assertLessEqual(len(trimmed["tester"]["findings"][0]), 4000)


class FakePort:
    """Records the user prompt; replies with valid stage JSON."""

    def __init__(self, reply=None):
        self.captured: list[str] = []
        self.reply = reply or ok_json()

    def complete(self, system_prompt, user_prompt, model=None):
        self.captured.append(user_prompt)
        return self.reply, {"input_tokens": 1, "output_tokens": 1,
                            "model": model or "fake"}


class TestCompactPromptAndContract(unittest.TestCase):
    def test_context_serialized_compactly_without_indent(self):
        port = FakePort()
        adapter = StageAdapter.__new__(StageAdapter)
        adapter.port = port
        context = {"mission": "m", "outputs": {
            "implementer": {"summary": "did things", "verdict": "GO"}}}
        adapter.run_stage("implementer", "sys", "do the thing", context, "test")
        msg = port.captured[0]
        # Compact separators, not indent=2 whitespace (ADR-011).
        self.assertIn('"summary":"did things"', msg)
        self.assertNotIn('"summary": "did things"', msg)

    def test_verdict_roles_get_the_short_contract(self):
        port = FakePort()
        adapter = StageAdapter.__new__(StageAdapter)
        adapter.port = port
        context = {"mission": "m", "outputs": {}}
        adapter.run_stage("reviewer", "sys", "review it", context, "review")
        self.assertIn(OUTPUT_CONTRACT_VERDICT.splitlines()[-2], port.captured[0])
        self.assertNotIn("challenges\": list of", port.captured[0])

    def test_build_roles_keep_the_full_contract(self):
        port = FakePort()
        adapter = StageAdapter.__new__(StageAdapter)
        adapter.port = port
        context = {"mission": "m", "outputs": {}}
        adapter.run_stage("implementer", "sys", "build it", context, "impl")
        self.assertIn("challenges", port.captured[0])
        self.assertIn(OUTPUT_CONTRACT, port.captured[0])


class TestIncrementalPaperTrail(unittest.TestCase):
    def test_jsonl_appended_per_stage_and_json_written_at_finalize(self):
        mission = {"name": "t-jsonl", "description": "d",
                   "interfaces": ["cli"], "profile": "lite"}
        tmp = tempfile.mkdtemp()
        Pipeline(mission, tmp, lambda q, s: False).run()  # blocks at 1st gate
        jsonl = (Path(tmp) / "stages.jsonl").read_text().strip().splitlines()
        # At least the architect stage was appended incrementally.
        self.assertGreaterEqual(len(jsonl), 1)
        first = json.loads(jsonl[0])
        # ADR-012: the negotiated capabilities record leads the paper
        # trail; the first stage record follows.
        stages = [json.loads(l) for l in jsonl]
        if first["stage"] == "capabilities":
            self.assertIn("context_chars", first["capabilities"])
            self.assertLessEqual(1, len(stages) - 1)
        else:
            self.assertEqual(first["stage"], "architect")
        # The pretty stages.json still exists for readers (finalize wrote it).
        self.assertTrue((Path(tmp) / "stages.json").exists())

    def test_resume_falls_back_to_jsonl_when_json_missing(self):
        mission = {"name": "t-jsonl-resume", "description": "d",
                   "interfaces": ["cli"], "profile": "lite"}
        tmp = tempfile.mkdtemp()
        Pipeline(mission, tmp, lambda q, s: False).run()  # blocks at 1st gate
        # Simulate a crash before finalize: json never written, jsonl intact.
        (Path(tmp) / "stages.json").unlink()
        resumed = Pipeline(mission, tmp, lambda q, s: False, resume=True).run()
        self.assertEqual(resumed["status"], "blocked")
        self.assertEqual(resumed["stage"], "interface-signoff")


if __name__ == "__main__":
    unittest.main()
