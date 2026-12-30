"""Tests for the ModelPort seam and the adapter registry (ADR-010).

Run: python -m unittest tests.test_model_ports

Wire formats are exercised against a local stub HTTP server (no network,
no keys): request path/headers/body, response extraction, usage
normalization and retry-on-429 for every port family.
"""

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from league_harness.model_ports import OutOfCredit
from league_harness.adapters import (AdapterError, StageAdapter,
                                     build_adapter)
from league_harness.model_ports import (ADAPTER_REGISTRY, MockPort,
                                        OPEN_SOURCE_LOCAL_ADAPTERS,
                                        build_port, list_adapters)


class RecordingHandler(BaseHTTPRequestHandler):
    """Records every request; replies from a scripted list of responses."""

    requests: list[dict] = []
    responses: list[dict] = []  # each: {"status": int, "body": dict}

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        RecordingHandler.requests.append({
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body,
        })
        reply = RecordingHandler.responses[len(RecordingHandler.requests) - 1]
        data = json.dumps(reply["body"]).encode()
        self.send_response(reply["status"])
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass  # keep test output clean


class StubServer:
    def __init__(self):
        RecordingHandler.requests = []
        RecordingHandler.responses = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), RecordingHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    @property
    def last(self) -> dict:
        return RecordingHandler.requests[-1]


class EnvFixture(unittest.TestCase):
    """Isolated env vars per test; auto-cleaned."""

    VARS = ["LEAGUE_ADAPTER", "MISTRAL_API_KEY", "MISTRAL_BASE_URL", "MISTRAL_MODEL",
            "MISTRAL_AGENT_ID",
            "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
            "GEMINI_API_KEY", "GOOGLE_BASE_URL", "GOOGLE_MODEL",
            "OLLAMA_URL", "OLLAMA_MODEL", "OPENAI_BASE_URL", "OPENAI_API_KEY",
            "OPENAI_MODEL", "OPENCLAW_URL", "OPENCLAW_TOKEN",
            "HF_TOKEN", "HF_BASE_URL", "HF_MODEL",
            "VLLM_URL", "VLLM_MODEL", "LLAMACPP_URL", "LLAMACPP_MODEL",
            "LMSTUDIO_URL", "LMSTUDIO_MODEL",
            "QWEN_API_KEY", "QWEN_BASE_URL", "QWEN_MODEL",
            "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
            "GLM_API_KEY", "GLM_BASE_URL", "GLM_MODEL",
            "KIMI_API_KEY", "KIMI_BASE_URL", "KIMI_MODEL",
            "OPENAI_API_URL", "OPENAI_GPT_MODEL",
            "OPENROUTER_API_KEY", "OPENROUTER_BASE_URL", "OPENROUTER_MODEL"]

    def setUp(self):
        self.saved = {v: os.environ.pop(v, None) for v in self.VARS}
        # These wire tests pin the NON-streaming transport (the code path
        # LEAGUE_STREAM=0 selects); streaming has its own tests in
        # tests/test_memory_speed.py (ADR-011).
        os.environ["LEAGUE_STREAM"] = "0"

    def tearDown(self):
        for v, val in self.saved.items():
            if val is None:
                os.environ.pop(v, None)
            else:
                os.environ[v] = val
        os.environ.pop("LEAGUE_STREAM", None)


def ok_json(summary="ok", verdict="GO"):
    return json.dumps({"summary": summary, "verdict": verdict, "passed": True,
                       "tests_passed": True, "findings": [], "decisions": [],
                       "challenges": [], "artifacts": []})


class TestRegistry(EnvFixture):
    def test_registry_has_the_named_adapters(self):
        self.assertEqual(sorted(ADAPTER_REGISTRY), sorted(
            ["mock", "mistral", "mistral-agents", "anthropic", "google",
             "huggingface", "ollama", "openai-compat", "openclaw", "vllm",
             "llamacpp", "lmstudio", "qwen", "deepseek", "glm", "kimi",
             "openai", "openrouter"]))

    def test_open_source_local_designations(self):
        self.assertEqual(OPEN_SOURCE_LOCAL_ADAPTERS, (
            "deepseek", "glm", "huggingface", "kimi", "llamacpp", "lmstudio",
            "mock", "ollama", "openai-compat", "openclaw", "qwen", "vllm"))

    def test_list_adapters_dump_is_complete(self):
        rows = list_adapters()
        self.assertEqual(len(rows), 18)
        for row in rows:
            self.assertIn(row["adapter"], ADAPTER_REGISTRY)
            self.assertTrue(row["notes"])

    def test_unknown_adapter_names_fail_cleanly(self):
        for bad in ("", "gpt", "Nonexistent"):
            with self.assertRaises(AdapterError):
                build_port(bad)
            with self.assertRaises(AdapterError):
                build_adapter({"adapter": bad})

    def test_remote_adapters_fail_fast_without_key(self):
        for name, key_env in [("qwen", "QWEN_API_KEY"),
                              ("deepseek", "DEEPSEEK_API_KEY"),
                              ("glm", "GLM_API_KEY"),
                              ("kimi", "KIMI_API_KEY"),
                              ("mistral", "MISTRAL_API_KEY"),
                              ("mistral-agents", "MISTRAL_API_KEY"),
                              ("huggingface", "HF_TOKEN"),
                              ("anthropic", "ANTHROPIC_API_KEY")]:
            with self.assertRaises(AdapterError) as ctx:
                build_adapter({"adapter": name})
            self.assertIn(key_env, str(ctx.exception))

    def test_openai_compat_requires_base_url(self):
        with self.assertRaises(AdapterError) as ctx:
            build_adapter({"adapter": "openai-compat", "model": "m"})
        self.assertIn("OPENAI_BASE_URL", str(ctx.exception))

    def test_ollama_needs_a_model(self):
        with self.assertRaises(AdapterError) as ctx:
            build_adapter({"adapter": "ollama"})
        self.assertIn("OLLAMA_MODEL", str(ctx.exception))
        os.environ["OLLAMA_MODEL"] = "qwen3:14b"
        self.assertIsInstance(build_adapter({"adapter": "ollama"}), StageAdapter)

    def test_build_adapter_routes_every_live_name_to_stage_adapter(self):
        os.environ["MISTRAL_API_KEY"] = "k"
        os.environ["MISTRAL_AGENT_ID"] = "ag-123"
        os.environ["ANTHROPIC_API_KEY"] = "k"
        os.environ["GEMINI_API_KEY"] = "k"
        os.environ["HF_TOKEN"] = "k"
        os.environ["OLLAMA_MODEL"] = "llama3.3"
        os.environ["OPENAI_BASE_URL"] = "http://localhost:8000/v1"
        os.environ["OPENAI_MODEL"] = "m"
        os.environ["VLLM_MODEL"] = "qwen3-14b"
        os.environ["LLAMACPP_MODEL"] = "qwen3-14b"
        os.environ["LMSTUDIO_MODEL"] = "qwen3-14b"
        os.environ["QWEN_API_KEY"] = "k"
        os.environ["DEEPSEEK_API_KEY"] = "k"
        os.environ["GLM_API_KEY"] = "k"
        os.environ["KIMI_API_KEY"] = "k"
        os.environ["OPENAI_API_KEY"] = "k"
        os.environ["OPENROUTER_API_KEY"] = "k"
        os.environ["OPENROUTER_MODEL"] = "a/b"
        for name in ("mistral", "mistral-agents", "anthropic", "google",
                     "huggingface", "ollama", "openai-compat", "openclaw",
                     "vllm", "llamacpp", "lmstudio", "qwen", "deepseek",
                     "glm", "kimi", "openai", "openrouter"):
            # Building an adapter never dials the network (openclaw resolves
            # to its localhost default and constructs); only a run does.
            adapter = build_adapter({"adapter": name})
            self.assertIsInstance(adapter, StageAdapter, name)
            self.assertEqual(adapter.name, name)

    def test_openclaw_resolves_without_model_or_key(self):
        # The gateway routes to the configured agent: no model, no key,
        # and localhost base URL by default.
        os.environ["OPENCLAW_URL"] = "http://localhost:18789/v1"
        port = build_port("openclaw")
        cfg = port.resolve_config()
        self.assertTrue(cfg["is_local"])
        self.assertIsNone(cfg["model"])


class TestOpenAICompatWire(EnvFixture):
    def test_request_shape_auth_and_usage(self):
        stub = StubServer()
        try:
            RecordingHandler.responses = [{"status": 200, "body": {
                "choices": [{"message": {"content": ok_json()}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7}}}]
            os.environ["OPENAI_BASE_URL"] = stub.url
            os.environ["OPENAI_API_KEY"] = "sk-test"
            port = build_port("openai-compat")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
            text, usage = port.complete("sys", "user", "my-model")
            self.assertEqual(json.loads(text)["verdict"], "GO")
            self.assertEqual(usage, {"input_tokens": 11,
                                     "output_tokens": 7, "model": "my-model"})
            req = stub.last
            self.assertEqual(req["path"], "/chat/completions")
            self.assertEqual(req["headers"].get("authorization"), "Bearer sk-test")
            self.assertEqual(req["body"]["model"], "my-model")
            self.assertEqual(req["body"]["messages"][0]["role"], "system")
            self.assertEqual(req["body"]["temperature"], 0.2)
        finally:
            stub.close()

    def test_retry_on_429_then_success(self):
        stub = StubServer()
        try:
            RecordingHandler.responses = [
                {"status": 429, "body": {"error": "rate limited"}},
                {"status": 200, "body": {
                    "choices": [{"message": {"content": ok_json()}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1}}},
            ]
            os.environ["OPENAI_BASE_URL"] = stub.url
            port = build_port("openai-compat", min_interval_seconds=0)
            import league_harness.model_ports as mp
            original_sleep = mp.time.sleep
            mp.time.sleep = lambda s: None
            try:
                port.complete("sys", "user", "m")
            finally:
                mp.time.sleep = original_sleep
            self.assertEqual(len(RecordingHandler.requests), 2)
        finally:
            stub.close()

    def call_failing(self, status, body, retries):
        stub = StubServer()
        self.addCleanup(stub.close)
        RecordingHandler.responses = [{"status": status, "body": body}] * retries
        os.environ["OPENAI_BASE_URL"] = stub.url
        port = build_port("openai-compat")
        port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=retries)
        with mock.patch("league_harness.model_ports.time.sleep"), \
                self.assertRaises(AdapterError) as caught:
            port.complete("sys", "user", "m")
        self.error = caught.exception
        return str(self.error), len(RecordingHandler.requests)

    def test_giving_up_says_what_the_service_answered(self):
        for stream in ("0", "1"):
            os.environ["LEAGUE_STREAM"] = stream
            message, calls = self.call_failing(503, {"error": "overloaded"}, 2)
            self.assertIn("503", message)
            self.assertIn("overloaded", message)
            self.assertEqual(calls, 2)

    def test_a_model_that_never_answers_is_not_paid_twice(self):
        for stream in ("0", "1"):
            os.environ["LEAGUE_STREAM"] = stream
            os.environ["OPENAI_API_KEY"] = "k"
            port = build_port("openai")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=3)
            with mock.patch("urllib.request.urlopen",
                            side_effect=TimeoutError("timed out")) as call, \
                    self.assertRaises(AdapterError):
                port.complete("sys", "user", "m")
            self.assertEqual(call.call_count, 1)

    def test_an_empty_balance_is_not_retried(self):
        message, calls = self.call_failing(
            429, {"error": {"code": "insufficient_quota",
                            "message": "You have no credits"}}, 3)
        self.assertIn("no credits", message)
        self.assertEqual(calls, 1)

    def test_an_account_that_cannot_pay_is_told_apart(self):
        for status, text, unpaid in (
                (402, "Insufficient Balance", True),
                (400, "Your credit balance is too low", True),
                (429, "You exceeded your current quota", True),
                (429, "Too many requests", False),
                (503, "overloaded", False)):
            for stream in ("0", "1"):
                with self.subTest(status=status, text=text, stream=stream):
                    os.environ["LEAGUE_STREAM"] = stream
                    self.call_failing(status, {"error": text}, 2)
                    self.assertEqual(isinstance(self.error, OutOfCredit), unpaid)

    def test_content_parts_are_normalized(self):
        stub = StubServer()
        try:
            RecordingHandler.responses = [{"status": 200, "body": {
                "choices": [{"message": {"content": [
                    {"type": "thinking", "thinking": "hmm"},
                    {"type": "text", "text": ok_json()},
                ]}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 2}}}]
            os.environ["OPENAI_BASE_URL"] = stub.url
            port = build_port("openai-compat")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
            text, _ = port.complete("sys", "user", "m")
            self.assertEqual(json.loads(text)["summary"], "ok")
        finally:
            stub.close()

    def test_openclaw_omits_model_when_none(self):
        stub = StubServer()
        try:
            RecordingHandler.responses = [{"status": 200, "body": {
                "choices": [{"message": {"content": ok_json()}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}}]
            os.environ["OPENCLAW_URL"] = stub.url
            port = build_port("openclaw")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
            port.complete("sys", "user")
            self.assertNotIn("model", stub.last["body"])
            self.assertEqual(stub.last["path"], "/chat/completions")
        finally:
            stub.close()


class TestOpenAIWire(EnvFixture):
    """api.openai.com, next to a separate openai-compat endpoint (ADR-020)."""

    def test_it_ignores_the_settings_of_the_generic_adapter(self):
        os.environ.update({"OPENAI_API_KEY": "k", "OPENAI_MODEL": "local-model",
                           "OPENAI_BASE_URL": "http://localhost:8000/v1"})
        cfg = build_port("openai").resolve_config()
        self.assertEqual(cfg["base_url"], "https://api.openai.com/v1")
        self.assertEqual(cfg["model"], ADAPTER_REGISTRY["openai"]["default_model"])

    def test_no_temperature_and_streams_ask_for_token_counts(self):
        os.environ.update({"OPENAI_API_KEY": "k", "LEAGUE_STREAM": "1"})
        port = build_port("openai")
        with mock.patch.object(port.pacer, "post_stream",
                               return_value=(ok_json(), {})) as post:
            port.complete("sys", "user")
        body = post.call_args.args[1]
        self.assertNotIn("temperature", body)
        self.assertEqual(body["stream_options"], {"include_usage": True})

    def test_other_services_keep_their_request(self):
        os.environ.update({"MISTRAL_API_KEY": "k", "LEAGUE_STREAM": "1"})
        port = build_port("mistral")
        with mock.patch.object(port.pacer, "post_stream",
                               return_value=(ok_json(), {})) as post:
            port.complete("sys", "user")
        body = post.call_args.args[1]
        self.assertEqual(body["temperature"], 0.2)
        self.assertNotIn("stream_options", body)


    def test_reply_length_can_be_capped(self):
        os.environ.update({"MISTRAL_API_KEY": "k", "OPENAI_API_KEY": "k",
                           "LEAGUE_STREAM": "1"})
        for name, limit, field in (("mistral", "500", "max_tokens"),
                                   ("openai", "500", "max_completion_tokens"),
                                   ("mistral", "lots", None)):
            port = build_port(name)
            with self.subTest(name=name, limit=limit), \
                    mock.patch.dict(os.environ, {"LEAGUE_MAX_TOKENS": limit}), \
                    mock.patch.object(port.pacer, "post_stream",
                                      return_value=(ok_json(), {})) as post:
                port.complete("sys", "user")
                body = post.call_args.args[1]
                sent = {k: v for k, v in body.items() if k.startswith("max_")}
                self.assertEqual(sent, {field: 500} if field else {})


class TestAnthropicWire(EnvFixture):
    def test_messages_endpoint_headers_and_usage(self):
        stub = StubServer()
        try:
            RecordingHandler.responses = [{"status": 200, "body": {
                "content": [{"type": "text", "text": ok_json()}],
                "usage": {"input_tokens": 5, "output_tokens": 3}}}]
            os.environ["ANTHROPIC_BASE_URL"] = stub.url
            os.environ["ANTHROPIC_API_KEY"] = "ak-test"
            port = build_port("anthropic")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
            text, usage = port.complete("sys", "user", "claude-x")
            self.assertEqual(stub.last["path"], "/messages")
            self.assertEqual(stub.last["headers"].get("x-api-key"), "ak-test")
            self.assertEqual(stub.last["headers"].get("anthropic-version"),
                             "2023-06-01")
            self.assertEqual(stub.last["body"]["system"], "sys")
            self.assertEqual(stub.last["body"]["model"], "claude-x")
            self.assertEqual(usage, {"input_tokens": 5, "output_tokens": 3,
                                     "model": "claude-x"})
            self.assertEqual(json.loads(text)["verdict"], "GO")
        finally:
            stub.close()


    def test_current_models_get_a_request_they_accept(self):
        body, headers = self._send("claude-opus-5-6")
        self.assertNotIn("temperature", body)
        self.assertEqual(body["max_tokens"], 16000)
        self.assertEqual(body["fallbacks"], "default")
        self.assertEqual(headers.get("anthropic-beta"),
                         "server-side-fallback-2026-07-01")

    def test_models_without_a_fallback_are_not_sent_one(self):
        body, headers = self._send("claude-haiku-5-5")
        self.assertNotIn("fallbacks", body)
        self.assertNotIn("anthropic-beta", headers)

    def test_unfinished_and_declined_replies_are_errors(self):
        for reason, words in (("max_tokens", "cut off"), ("refusal", "declined")):
            with self.assertRaises(AdapterError) as ctx:
                self._send("claude-opus-5-6", stop_reason=reason)
            self.assertIn(words, str(ctx.exception))

    def test_streamed_reply_drops_thinking_and_keeps_both_counts(self):
        text, usage = self._stream([
            {"type": "message_start",
             "message": {"usage": {"input_tokens": 7, "output_tokens": 1}}},
            {"type": "content_block_delta",
             "delta": {"type": "thinking_delta", "thinking": "hmm"}},
            {"type": "content_block_delta",
             "delta": {"type": "text_delta", "text": ok_json()}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
             "usage": {"output_tokens": 30}}])
        self.assertEqual(json.loads(text)["verdict"], "GO")
        self.assertEqual((usage["input_tokens"], usage["output_tokens"]), (7, 30))

    def test_streamed_failures_are_errors(self):
        for event, words in (
                ({"type": "message_delta", "delta": {"stop_reason": "max_tokens"},
                  "usage": {"output_tokens": 9}}, "cut off"),
                ({"type": "error", "error": {"type": "overloaded_error",
                                             "message": "Overloaded"}},
                 "overloaded_error")):
            with self.assertRaises(AdapterError) as ctx:
                self._stream([event])
            self.assertIn(words, str(ctx.exception))

    def _send(self, model, stop_reason="end_turn"):
        stub = StubServer()
        try:
            RecordingHandler.responses = [{"status": 200, "body": {
                "content": [{"type": "text", "text": ok_json()}],
                "stop_reason": stop_reason, "usage": {}}}]
            os.environ["ANTHROPIC_BASE_URL"] = stub.url
            port = build_port("anthropic")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
            port.complete("sys", "user", model)
            return stub.last["body"], stub.last["headers"]
        finally:
            stub.close()

    def _stream(self, events):
        os.environ["LEAGUE_STREAM"] = "1"
        os.environ["ANTHROPIC_API_KEY"] = "ak-test"
        raw = "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()
        port = build_port("anthropic")
        port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(raw)):
            return port.complete("sys", "user")


class TestDefaultAdapter(EnvFixture):
    """A mission that names no adapter runs on Claude (ADR-019)."""

    def test_claude_answers_when_the_mission_names_nobody(self):
        os.environ["ANTHROPIC_API_KEY"] = "ak-test"
        adapter = build_adapter({})
        self.assertEqual(adapter.name, "anthropic")
        self.assertEqual(adapter.port.resolve_config()["model"],
                         "claude-opus-5-6")

    def test_without_a_key_it_stops_and_never_fakes_a_run(self):
        with self.assertRaises(AdapterError) as ctx:
            build_adapter({})
        self.assertIn("ANTHROPIC_API_KEY", str(ctx.exception))
        self.assertIn("--adapter mock", str(ctx.exception))

    def test_league_adapter_changes_the_default_but_not_a_mission(self):
        os.environ["LEAGUE_ADAPTER"] = "mock"
        self.assertEqual(build_adapter({}).name, "mock")
        os.environ["MISTRAL_API_KEY"] = "k"
        self.assertEqual(build_adapter({"adapter": "mistral"}).name, "mistral")


class TestGoogleWire(EnvFixture):
    def test_generatecontent_path_and_usage(self):
        stub = StubServer()
        try:
            RecordingHandler.responses = [{"status": 200, "body": {
                "candidates": [{"content": {"parts": [{"text": ok_json()}]}}],
                "usageMetadata": {"promptTokenCount": 9,
                                  "candidatesTokenCount": 4,
                                  "thoughtsTokenCount": 6}}}]
            os.environ["GOOGLE_BASE_URL"] = stub.url
            os.environ["GEMINI_API_KEY"] = "gk-test"
            port = build_port("google")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
            text, usage = port.complete("sys", "user", "gemini-x")
            self.assertTrue(stub.last["path"].startswith(
                "/models/gemini-x:generateContent"))
            self.assertNotIn("gk-test", stub.last["path"])
            self.assertEqual(stub.last["headers"]["x-goog-api-key"], "gk-test")
            self.assertEqual(stub.last["body"]["systemInstruction"]
                             ["parts"][0]["text"], "sys")
            self.assertEqual(usage, {"input_tokens": 9, "output_tokens": 10,
                                     "model": "gemini-x"})
            self.assertEqual(json.loads(text)["passed"], True)
        finally:
            stub.close()


class TestOllamaWire(EnvFixture):
    def test_native_api_chat(self):
        stub = StubServer()
        try:
            RecordingHandler.responses = [{"status": 200, "body": {
                "message": {"role": "assistant", "content": ok_json()},
                "prompt_eval_count": 21, "eval_count": 8}}]
            os.environ["OLLAMA_URL"] = stub.url
            os.environ["OLLAMA_MODEL"] = "qwen3:14b"
            port = build_port("ollama")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
            text, usage = port.complete("sys", "user")
            self.assertEqual(stub.last["path"], "/api/chat")
            self.assertEqual(stub.last["body"]["model"], "qwen3:14b")
            self.assertIs(stub.last["body"]["stream"], False)
            self.assertEqual(usage, {"input_tokens": 21, "output_tokens": 8,
                                     "model": "qwen3:14b"})
            self.assertEqual(json.loads(text)["verdict"], "GO")
        finally:
            stub.close()


class TestMistralAgentsWire(EnvFixture):
    """The Mistral Agents API wire (what the official SDK's
    client.agents.complete() calls): POST /v1/agents/completions."""

    def test_agents_completions_request_shape_auth_and_usage(self):
        stub = StubServer()
        try:
            RecordingHandler.responses = [{"status": 200, "body": {
                "id": "agc-1", "object": "chat.completion",
                "model": "mistral-medium-latest",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant",
                                         "content": ok_json()}}],
                "usage": {"prompt_tokens": 13, "completion_tokens": 5,
                          "total_tokens": 18}}}]
            os.environ["MISTRAL_BASE_URL"] = stub.url
            os.environ["MISTRAL_API_KEY"] = "sk-test"
            port = build_port("mistral-agents")
            port.pacer = type(port.pacer)(min_interval_seconds=0, max_retries=1)
            text, usage = port.complete("sys", "user", "ag-123")
            self.assertEqual(json.loads(text)["verdict"], "GO")
            self.assertEqual(usage, {"input_tokens": 13, "output_tokens": 5,
                                     "model": "ag-123"})
            req = stub.last
            self.assertEqual(req["path"], "/agents/completions")
            self.assertEqual(req["headers"].get("authorization"),
                             "Bearer sk-test")
            self.assertEqual(req["body"]["agent_id"], "ag-123")
            self.assertNotIn("model", req["body"])
            self.assertEqual(req["body"]["messages"][0],
                             {"role": "system", "content": "sys"})
            self.assertEqual(req["body"]["messages"][1],
                             {"role": "user", "content": "user"})
            self.assertEqual(req["body"]["temperature"], 0.2)
        finally:
            stub.close()

    def test_agent_id_is_required(self):
        os.environ["MISTRAL_API_KEY"] = "k"
        with self.assertRaises(AdapterError) as ctx:
            build_adapter({"adapter": "mistral-agents"})
        self.assertIn("MISTRAL_AGENT_ID", str(ctx.exception))
        os.environ["MISTRAL_AGENT_ID"] = "ag-123"
        self.assertIsInstance(build_adapter({"adapter": "mistral-agents"}),
                              StageAdapter)


class TestHuggingFacePreset(EnvFixture):
    def test_router_defaults_and_hub_model_ids(self):
        os.environ["HF_TOKEN"] = "hf-test"
        port = build_port("huggingface")
        cfg = port.resolve_config("Qwen/Qwen3-32B:fastest")
        self.assertEqual(cfg["base_url"], "https://router.huggingface.co/v1")
        self.assertEqual(cfg["api_key"], "hf-test")
        self.assertEqual(cfg["model"], "Qwen/Qwen3-32B:fastest")
        self.assertFalse(cfg["is_local"])
        self.assertTrue(port.spec["open_source_local"])
        self.assertEqual(port.resolve_config()["model"], "Qwen/Qwen3-32B")


class TestLocalServingPresets(EnvFixture):
    """vllm / llamacpp / lmstudio: named localhost presets over the
    OpenAI-compatible wire, no key, fail-fast local preflight."""

    PRESETS = (("vllm", "VLLM_URL", "VLLM_MODEL", "http://localhost:8000/v1"),
               ("llamacpp", "LLAMACPP_URL", "LLAMACPP_MODEL",
                "http://localhost:8080/v1"),
               ("lmstudio", "LMSTUDIO_URL", "LMSTUDIO_MODEL",
                "http://localhost:1234/v1"))

    def test_defaults_are_loopback_and_keyless(self):
        for name, url_env, model_env, default in self.PRESETS:
            with self.subTest(adapter=name):
                port = build_port(name)
                self.assertEqual(port.spec["default_base_url"], default)
                self.assertIsNone(port.spec["key_env"])
                self.assertTrue(port.spec["open_source_local"])
                cfg = port.resolve_config("local-model")
                self.assertTrue(cfg["is_local"])
                self.assertEqual(cfg["api_key"], "")

    def test_named_presets_hit_chat_completions_without_key(self):
        for name, url_env, model_env, _default in self.PRESETS:
            with self.subTest(adapter=name):
                stub = StubServer()
                try:
                    RecordingHandler.responses = [{"status": 200, "body": {
                        "choices": [{"message": {"content": ok_json()}}],
                        "usage": {"prompt_tokens": 3,
                                  "completion_tokens": 2}}}]
                    os.environ[url_env] = stub.url
                    os.environ[model_env] = "local-model"
                    port = build_port(name)
                    port.pacer = type(port.pacer)(min_interval_seconds=0,
                                                  max_retries=1)
                    text, usage = port.complete("sys", "user")
                    self.assertEqual(json.loads(text)["verdict"], "GO")
                    self.assertEqual(stub.last["path"], "/chat/completions")
                    self.assertEqual(stub.last["body"]["model"], "local-model")
                    self.assertNotIn("authorization", stub.last["headers"])
                    self.assertEqual(usage["model"], "local-model")
                finally:
                    stub.close()


class TestStageAdapter(EnvFixture):
    def test_parse_fenced_json(self):
        out = StageAdapter._parse("```json\n" + ok_json() + "\n```",
                                  "tester", "test")
        self.assertEqual(out["stage"], "test")
        self.assertEqual(out["verdict"], "GO")

    def test_parse_chatty_model_falls_back(self):
        out = StageAdapter._parse("blah blah not json", "ux", "ui")
        self.assertIn("parse_error", out)
        self.assertIn("not valid JSON", out["findings"][0])

    def test_parse_json_that_is_not_an_object_falls_back(self):
        out = StageAdapter._parse('["a finding"]', "reviewer", "s")
        self.assertIn("parse_error", out)

    def test_mock_port_end_to_end_meters_zero(self):
        adapter = StageAdapter(MockPort("mock"))
        out = adapter.run_stage("architect", "sys", "do the thing",
                                {"mission": "m", "outputs": {}}, "architect")
        self.assertEqual(out["verdict"], "GO")
        self.assertEqual(out["usage"], {"input_tokens": 0, "output_tokens": 0,
                                        "model": "mock"})


class TestCliAdapterSurface(EnvFixture):
    """The CLI accepts every registered adapter name and fails cleanly."""

    def setUp(self):
        super().setUp()
        from league_harness.cli import main
        self.main = main
        self.tmp = tempfile.mkdtemp()
        self.spec = os.path.join(self.tmp, "m.json")
        with open(self.spec, "w") as f:
            json.dump({"name": "m", "description": "d", "interfaces": ["cli"],
                       "profile": "lite", "adapter": "mock"}, f)

    def test_cli_rejects_unknown_adapter_names(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                self.main(["run", self.spec, "--adapter", "grok",
                           "--auto-approve"])

    def test_cli_mock_run_completes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = self.main(["run", self.spec, "--adapter", "mock",
                            "--auto-approve", "--out",
                            os.path.join(self.tmp, "runs")])
        self.assertEqual(rc, 0)

    def test_cli_live_adapter_without_config_fails_fast(self):
        # qwen without QWEN_API_KEY: adapter error, clean exit, no run.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(io.StringIO()):
                rc = self.main(["run", self.spec, "--adapter", "qwen",
                                "--auto-approve"])
        self.assertNotEqual(rc, 0)
        self.assertIn("adapter error", err.getvalue())


if __name__ == "__main__":
    unittest.main()
