"""ModelPort: the provider-agnostic transport seam (Phase 1, ADR-010).

Every backend the harness can run on is a named adapter in ADAPTER_REGISTRY.
Each transport family (kind) implements the same tiny interface:

    complete(system_prompt, user_prompt, model) -> (text, usage)

Ports own the wire format only: endpoint, auth header shape, request body,
response extraction, retry/backoff and usage normalization. Prompt building,
the output contract and JSON parsing live in adapters.StageAdapter, shared
by every provider (one code path, N named ways in).

Config is 12-factor throughout: keys and endpoints come from environment
variables, never from code, mission specs or chat. Localhost endpoints
(Ollama, OpenClaw, vLLM, llama.cpp, LM Studio) never require a key, and use
a shorter timeout: a local endpoint that is not answering should fail fast
instead of burning the remote-endpoint retry budget.

Designations (owner's decision, Nov 2026, extended by ADR-015): ollama,
openai-compat, openclaw, qwen, deepseek, glm, kimi, huggingface, vllm,
llamacpp and lmstudio are the open-source / local-model routes. Claude
(anthropic) is the default for missions that name no adapter (ADR-019).
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable


class AdapterError(Exception):
    """Raised when an adapter cannot be resolved or a port fails."""


class OutOfCredit(AdapterError):
    """The account cannot pay for the call: no credit, or a used-up plan."""


# Used when a mission names no adapter (ADR-019). LEAGUE_ADAPTER changes it
# for one computer without editing any mission.
DEFAULT_ADAPTER = "anthropic"


def default_adapter() -> str:
    return os.environ.get("LEAGUE_ADAPTER", "").strip() or DEFAULT_ADAPTER


# ---------------------------------------------------------------------------
# Registry: one entry per named adapter.
# ---------------------------------------------------------------------------

ADAPTER_REGISTRY: dict[str, dict[str, Any]] = {
    "mock": {
        "kind": "mock",
        "requires_key": False,
        "open_source_local": True,
        "base_url_env": None,
        "key_env": None,
        "model_env": None,
        "default_base_url": None,
        "default_model": "mock",
        "notes": "Deterministic offline adapter for dry runs and tests.",
    },
    "mistral": {
        "kind": "openai",
        "requires_key": True,
        "open_source_local": False,
        "base_url_env": "MISTRAL_BASE_URL",
        "key_env": "MISTRAL_API_KEY",
        "model_env": "MISTRAL_MODEL",
        "default_base_url": "https://api.mistral.ai/v1",
        "default_model": "mistral-large-latest",
        "notes": "Mistral API (api.mistral.ai).",
    },
    "mistral-agents": {
        "kind": "mistral-agents",
        "requires_key": True,
        "open_source_local": False,
        "base_url_env": "MISTRAL_BASE_URL",
        "key_env": "MISTRAL_API_KEY",
        "model_env": "MISTRAL_AGENT_ID",
        "default_base_url": "https://api.mistral.ai/v1",
        "default_model": None,  # an agent id is required; no default agent
        "notes": "Mistral Agents API - the wire behind the official mistralai "
                 "SDK's client.agents.complete(): POST /v1/agents/completions "
                 "with agent_id + messages. The agent's instructions, tools and "
                 "connectors are configured on the agent itself (console.mistral.ai "
                 "or the Agents API); the harness supplies only the messages. Set "
                 "MISTRAL_AGENT_ID (or the mission's 'model') to the agent id. "
                 "Stateless single completions; the stateful Conversations API is "
                 "out of scope for this seam.",
    },
    "anthropic": {
        "kind": "anthropic",
        "requires_key": True,
        "open_source_local": False,
        "base_url_env": "ANTHROPIC_BASE_URL",
        "key_env": "ANTHROPIC_API_KEY",
        "model_env": "ANTHROPIC_MODEL",
        "default_base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-opus-5-6",
        "notes": "Anthropic Messages API (own wire format). The default "
                 "adapter for missions that name none.",
    },
    "google": {
        "kind": "google",
        "requires_key": True,
        "open_source_local": False,
        "base_url_env": "GOOGLE_BASE_URL",
        "key_env": "GEMINI_API_KEY",
        "model_env": "GOOGLE_MODEL",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-4-hydrogen",
        "notes": "Google Gemini API (generateContent wire format).",
    },
    "openai": {
        "kind": "openai",
        "requires_key": True,
        "open_source_local": False,
        # Not OPENAI_BASE_URL / OPENAI_MODEL: those configure openai-compat,
        # and a run can use both at once (ADR-020).
        "base_url_env": "OPENAI_API_URL",
        "key_env": "OPENAI_API_KEY",
        "model_env": "OPENAI_GPT_MODEL",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-6.2-sol",
        "temperature": None,  # OpenAI: leave it out for GPT-6 models
        "stream_usage": True,
        "notes": "OpenAI API (api.openai.com), Chat Completions.",
    },
    "openrouter": {
        "kind": "openai",
        "requires_key": True,
        "open_source_local": False,
        "base_url_env": "OPENROUTER_BASE_URL",
        "key_env": "OPENROUTER_API_KEY",
        "model_env": "OPENROUTER_MODEL",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": None,
        "temperature": None,
        "stream_usage": True,
        "notes": "OpenRouter: one key for models of many providers. Set the "
                 "model to an id from openrouter.ai/models, for example "
                 "'openai/gpt-6.2-sol'.",
    },
    "huggingface": {
        "kind": "openai",
        "requires_key": True,
        "open_source_local": True,  # open-weight models routed by HF
        "base_url_env": "HF_BASE_URL",
        "key_env": "HF_TOKEN",
        "model_env": "HF_MODEL",
        "default_base_url": "https://router.huggingface.co/v1",
        "default_model": "Qwen/Qwen3-32B",
        "notes": "Hugging Face Inference Providers router (router.huggingface.co/v1): "
                 "the OpenAI-compatible endpoint that huggingface_hub's "
                 "InferenceClient and smolagents' InferenceClientModel call. "
                 "Models are Hub ids of open-weight models, optionally with a "
                 "provider suffix (e.g. 'Qwen/Qwen3-32B:fastest'). HF_TOKEN is "
                 "required (a free-tier token works).",
    },
    "ollama": {
        "kind": "ollama",
        "requires_key": False,
        "open_source_local": True,
        "base_url_env": "OLLAMA_URL",
        "key_env": None,
        "model_env": "OLLAMA_MODEL",
        "default_base_url": "http://localhost:11434",
        "default_model": None,
        "notes": "Dedicated Ollama adapter, native /api/chat. Localhost by "
                 "default, no key required. Set OLLAMA_MODEL or the mission's "
                 "'model' to the local model you pulled.",
    },
    "openai-compat": {
        "kind": "openai",
        "requires_key": False,  # remote endpoints need a key; localhost does not
        "open_source_local": True,
        "base_url_env": "OPENAI_BASE_URL",
        "key_env": "OPENAI_API_KEY",
        "model_env": "OPENAI_MODEL",
        "default_base_url": None,  # must be set; this is BYO-endpoint
        "default_model": None,
        "notes": "Generic open-source/local route: vLLM, llama.cpp, LM Studio, "
                 "OpenRouter, any OpenAI-compatible endpoint. Set OPENAI_BASE_URL "
                 "(required) and OPENAI_API_KEY only when the endpoint is remote.",
    },
    "openclaw": {
        "kind": "openai",
        "requires_key": False,  # gateway token optional; loopback by default
        "open_source_local": True,
        "base_url_env": "OPENCLAW_URL",
        "key_env": "OPENCLAW_TOKEN",
        "model_env": None,
        "default_base_url": "http://localhost:18789/v1",
        "default_model": None,
        "notes": "Talks to an OpenClaw Gateway's OpenAI-compatible "
                 "/chat/completions endpoint (enable gateway.http.endpoints."
                 "chatCompletions in your OpenClaw config; the endpoint is "
                 "operator-equivalent, keep it loopback-only). Set OPENCLAW_"
                 "TOKEN when your gateway uses token/password auth. The "
                 "gateway routes to your configured agent, so no model is "
                 "required. Second half (League role prompts as OpenClaw "
                 "skills) is a later roadmap phase.",
        "model_required": False,
    },
    "vllm": {
        "kind": "openai",
        "requires_key": False,
        "open_source_local": True,
        "base_url_env": "VLLM_URL",
        "key_env": None,
        "model_env": "VLLM_MODEL",
        "default_base_url": "http://localhost:8000/v1",
        "default_model": None,
        "notes": "Local vLLM server (`vllm serve <model>`): OpenAI-compatible "
                 "/chat/completions on :8000 by default, no key. Set VLLM_MODEL "
                 "(or the mission's 'model') to the served model name.",
    },
    "llamacpp": {
        "kind": "openai",
        "requires_key": False,
        "open_source_local": True,
        "base_url_env": "LLAMACPP_URL",
        "key_env": None,
        "model_env": "LLAMACPP_MODEL",
        "default_base_url": "http://localhost:8080/v1",
        "default_model": None,
        "notes": "Local llama.cpp server (`llama-server`): OpenAI-compatible "
                 "/chat/completions on :8080 by default, no key. The model is "
                 "fixed at server start; set LLAMACPP_MODEL (or the mission's "
                 "'model') to its name so usage metering records it.",
    },
    "lmstudio": {
        "kind": "openai",
        "requires_key": False,
        "open_source_local": True,
        "base_url_env": "LMSTUDIO_URL",
        "key_env": None,
        "model_env": "LMSTUDIO_MODEL",
        "default_base_url": "http://localhost:1234/v1",
        "default_model": None,
        "notes": "Local LM Studio server (Developer tab, or `lms server start`): "
                 "OpenAI-compatible /chat/completions on :1234 by default, no key. "
                 "Set LMSTUDIO_MODEL (or the mission's 'model') to the loaded "
                 "model's id.",
    },
    "qwen": {
        "kind": "openai",
        "requires_key": True,
        "open_source_local": True,  # open-weight model family, hosted endpoint
        "base_url_env": "QWEN_BASE_URL",
        "key_env": "QWEN_API_KEY",
        "model_env": "QWEN_MODEL",
        "default_base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-max",
        "notes": "Qwen (Alibaba) via the OpenAI-compatible DashScope endpoint.",
    },
    "deepseek": {
        "kind": "openai",
        "requires_key": True,
        "open_source_local": True,
        "base_url_env": "DEEPSEEK_BASE_URL",
        "key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_MODEL",
        "default_base_url": "https://api.deepseek.com",
        "default_model": "deepseek-v4-pro",
        "stream_usage": True,
        "notes": "DeepSeek via its OpenAI-compatible API. 'deepseek-flash' is "
                 "the cheaper model.",
    },
    "glm": {
        "kind": "openai",
        "requires_key": True,
        "open_source_local": True,
        "base_url_env": "GLM_BASE_URL",
        "key_env": "GLM_API_KEY",
        "model_env": "GLM_MODEL",
        "default_base_url": "https://api.z.ai/api/paas/v4",
        "default_model": "glm-5.3-flash",
        "notes": "GLM (Z.ai / Zhipu) via the OpenAI-compatible endpoint; "
                 "default model GLM 5.3 Flash.",
    },
    "kimi": {
        "kind": "openai",
        "requires_key": True,
        "open_source_local": True,
        "base_url_env": "KIMI_BASE_URL",
        "key_env": "KIMI_API_KEY",
        "model_env": "KIMI_MODEL",
        "default_base_url": "https://api.moonshot.ai/v1",
        "default_model": "kimi-k3",
        "notes": "Kimi K3 (Moonshot AI) via the OpenAI-compatible API.",
    },
}

OPEN_SOURCE_LOCAL_ADAPTERS = tuple(
    sorted(n for n, s in ADAPTER_REGISTRY.items() if s["open_source_local"]))

# A model can think for minutes without sending anything: Gemini needed more
# than 4 on a full design review.
REMOTE_TIMEOUT_SECONDS = 600
RETRY_STATUSES = (429, 500, 502, 503, 529)  # 529: Claude is overloaded
LOCAL_TIMEOUT_SECONDS = 30  # a silent local endpoint fails fast, not in minutes

PREFLIGHT_TIMEOUT_SECONDS = 2  # local pre-flight probe (ADR-011)


def streaming_enabled() -> bool:
    """Streaming (ADR-011): on by default; opt out with LEAGUE_STREAM=0.

    Streaming makes long generations observable (progress, early failure
    detection, a hard output cap) instead of a frozen 240s wait.
    """
    return os.environ.get("LEAGUE_STREAM", "1").strip().lower() not in ("0", "false", "no")


def max_output_chars() -> int:
    """Hard cap on a single stage's generated text (ADR-011).

    Guards against runaway generations; the lenient JSON parser keeps the
    truncated text and the gate fails it, which is the correct outcome for
    an unbounded answer.
    """
    try:
        return max(1000, int(os.environ.get("LEAGUE_MAX_OUTPUT_CHARS", "100000")))
    except ValueError:
        return 100000


# Capability negotiation (ADR-012): every adapter declares what it can do
# before the first stage runs; the harness records the negotiated record in
# the paper trail and degrades explicitly (bounce-back, context chunking)
# when a stage's needs exceed it. Limits are deliberately conservative
# char estimates, not trusted backend claims.
DEFAULT_CONTEXT_CHARS = 240000
MIN_CONTEXT_CHARS = 4000


def context_chars() -> int:
    """The negotiated context budget for one assembled stage prompt.

    LEAGUE_CONTEXT_CHARS overrides the adapter default.
    """
    try:
        return int(os.environ.get("LEAGUE_CONTEXT_CHARS",
                                  str(DEFAULT_CONTEXT_CHARS)))
    except ValueError:
        return DEFAULT_CONTEXT_CHARS


def negotiate(name: str, model: str | None = None) -> dict[str, Any]:
    """Build and validate the capability record for one adapter.

    Fail fast: a context budget below the minimum viable prompt (the stage
    contract plus boilerplate plus a floor of real context) can never fit,
    no matter how hard the degraded modes trim — the ADR-012 prototype
    showed that loop would spin uselessly, so it is rejected up front.
    """
    if name not in ADAPTER_REGISTRY:
        raise AdapterError(
            f"Unknown adapter {name!r}. Valid: {sorted(ADAPTER_REGISTRY)}.")
    caps: dict[str, Any] = {
        "adapter": name,
        "model": model,
        "streaming": streaming_enabled(),
        "json": "prompt",  # contract-enforced; no native JSON mode assumed
        "context_chars": context_chars(),
        "max_output_chars": max_output_chars(),
    }
    if caps["context_chars"] < MIN_CONTEXT_CHARS:
        raise AdapterError(
            f"Negotiated context budget is {caps['context_chars']} chars, "
            f"below the minimum viable prompt ({MIN_CONTEXT_CHARS}): the "
            f"stage contract plus boilerplate cannot fit. Raise "
            f"LEAGUE_CONTEXT_CHARS or the adapter default.")
    return caps


def _is_local(base_url: str) -> bool:
    """Loopback endpoints never require a key (ollama, openclaw, local vLLM)."""
    return ("localhost" in base_url
            or base_url.startswith("http://127.")
            or base_url.startswith("http://[::1]"))


def _timeout_for(base_url: str) -> int:
    return LOCAL_TIMEOUT_SECONDS if _is_local(base_url) else REMOTE_TIMEOUT_SECONDS


# ---------------------------------------------------------------------------
# Shared transport helpers: pacing, backoff, one JSON POST.
# ---------------------------------------------------------------------------

def _out_of_credit(reason: str) -> bool:
    """Waiting does not help here. HTTP 402 is the common answer; OpenAI sends
    429, like a rate limit, and Claude sends 400."""
    return reason.startswith("HTTP 402") or any(sign in reason for sign in (
        "insufficient_quota", "credit_balance_exhausted",
        "credit balance is too low", "reached your specified API usage limits"))


def _gave_up_waiting(e: Exception, timeout: int) -> bool:
    """The request arrived but no answer came in the full waiting time. The
    service may bill for that work, so asking again could cost twice."""
    return isinstance(e, TimeoutError) and timeout >= REMOTE_TIMEOUT_SECONDS


def _refusal(reason: str, message: str) -> AdapterError:
    # A quota that is still used up after every retry will not clear soon.
    used_up = reason.startswith("HTTP 429") and "quota" in reason.lower()
    kind = OutOfCredit if _out_of_credit(reason) or used_up else AdapterError
    return kind(message)


class Pacer:
    """Minimum interval between requests (owner's pace-and-space preference).

    Backoff for 429/5xx is exponential and capped; never hammer an API.
    """

    def __init__(self, min_interval_seconds: float = 1.0, max_retries: int = 5):
        self.min_interval = min_interval_seconds
        self.max_retries = max_retries
        self._last_call = 0.0
        self._lock = threading.Lock()

    def pace(self) -> None:
        # One lock across the sleep: with concurrent stages (parallel groups,
        # ADR-011) the minimum interval applies to the shared port, so two
        # threads can never fire requests closer together than the owner's
        # pace-and-space preference allows.
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()

    def post_json(self, url: str, body: dict[str, Any], headers: dict[str, str],
                  timeout: int = REMOTE_TIMEOUT_SECONDS,
                  label: str = "LLM backend") -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8")
        for attempt in range(1, self.max_retries + 1):
            self.pace()
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                reason = f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}"
                if e.code in RETRY_STATUSES and not _out_of_credit(reason):
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                raise _refusal(reason, f"{label} {reason}") from e
            except (OSError, http.client.HTTPException) as e:
                if attempt < self.max_retries and not _gave_up_waiting(e, timeout):
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                raise AdapterError(f"{label} timed out: {e}") from e
        raise _refusal(
            reason, f"{label} still failing after {self.max_retries} attempts. "
            f"Last answer: {reason}")

    def post_stream(self, url: str, body: dict[str, Any], headers: dict[str, str],
                    timeout: int = REMOTE_TIMEOUT_SECONDS,
                    label: str = "LLM backend",
                    extract: Callable[[dict[str, Any]], tuple[str, dict[str, Any]]]
                    | None = None,
                    sse: bool = True) -> tuple[str, dict[str, Any]]:
        """POST a streaming request and reduce it to (text, usage) (ADR-011).

        Handles both SSE payloads ("data: {...}" lines, [DONE] sentinel —
        OpenAI-compat, Anthropic, Gemini) and raw NDJSON (Ollama native).
        `extract(obj)` returns (text_piece, usage_update) per chunk. Retries
        apply while establishing the connection, matching post_json; a
        connection established then interrupted mid-stream is not retried
        (partial output is discarded and the error surfaces — an honest
        failure beats a silently duplicated generation).
        """
        data = json.dumps(body).encode("utf-8")
        for attempt in range(1, self.max_retries + 1):
            self.pace()
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                resp = urllib.request.urlopen(req, timeout=timeout)
                break
            except urllib.error.HTTPError as e:
                reason = f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}"
                if e.code in RETRY_STATUSES and not _out_of_credit(reason):
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                raise _refusal(reason, f"{label} {reason}") from e
            except (OSError, http.client.HTTPException) as e:
                if attempt < self.max_retries and not _gave_up_waiting(e, timeout):
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                raise AdapterError(f"{label} timed out: {e}") from e
        else:
            raise _refusal(
                reason, f"{label} still failing after {self.max_retries} "
                f"attempts. Last answer: {reason}")

        cap = max_output_chars()
        text_parts: list[str] = []
        usage: dict[str, Any] = {}
        chars = 0
        try:
            with resp:
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    if sse:
                        if not line.startswith("data:"):
                            continue  # event names/comments
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            break
                    else:
                        payload = line
                    try:
                        obj = json.loads(payload)
                    except json.JSONDecodeError:
                        continue  # tolerate a malformed chunk; the stream continues
                    if not isinstance(obj, dict):
                        continue
                    piece, usage_update = extract(obj) if extract else ("", {})
                    if piece:
                        text_parts.append(piece)
                        chars += len(piece)
                        if chars >= cap:
                            break  # hard output cap: stop reading, stop paying
                    if usage_update:
                        usage.update(usage_update)
        except (OSError, http.client.HTTPException) as e:
            # A stream interrupted mid-generation is an honest failure: the
            # partial output is discarded and the error surfaces as an
            # AdapterError (the pipeline only catches AdapterError).
            raise AdapterError(
                f"{label} stream interrupted: {e}") from e
        return "".join(text_parts), usage


def extract_text(content: Any) -> str:
    """Normalize chat message content to plain text.

    Reasoning models return content as a list of typed parts
    ({"type": "thinking", ...}, {"type": "text", "text": ...}); plain models
    return a string. Keep only the final text parts and discard thinking
    blocks: gates judge the answer, not the scratchpad.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "") for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ).strip()
    return str(content)


def _usage(input_tokens: int, output_tokens: int, model: str | None) -> dict[str, Any]:
    """Uniform metering shape across every provider (ADR-008)."""
    return {"input_tokens": int(input_tokens or 0),
            "output_tokens": int(output_tokens or 0),
            "model": model or "unknown"}


# ---------------------------------------------------------------------------
# Ports.
# ---------------------------------------------------------------------------

class ModelPort:
    """Minimal transport interface every backend port implements."""

    kind = "abstract"

    def __init__(self, name: str):
        if name not in ADAPTER_REGISTRY:
            raise AdapterError(
                f"Unknown adapter {name!r}. Valid: {sorted(ADAPTER_REGISTRY)}.")
        self.name = name
        self.spec = ADAPTER_REGISTRY[name]
        if self.spec["kind"] != self.kind:
            raise AdapterError(
                f"Adapter {name!r} has kind {self.spec['kind']!r}, not {self.kind!r}")
        self.pacer = Pacer()
        self._probed = False  # local pre-flight runs once per port (ADR-011)

    def capabilities(self, model: str | None = None) -> dict[str, Any]:
        """Negotiated capability record for this port (ADR-012)."""
        return negotiate(self.name, model)

    def _preflight(self, base_url: str) -> None:
        """Local pre-flight (ADR-011): a silent local endpoint fails in
        seconds with a clear message, not after 30s x retries per stage.
        Runs once per port instance; any HTTP response counts as alive
        (a 404 on / still proves something is listening on that port).
        """
        if self._probed or not _is_local(base_url):
            self._probed = True
            return
        self._probed = True
        try:
            urllib.request.urlopen(
                urllib.request.Request(base_url, method="GET"),
                timeout=PREFLIGHT_TIMEOUT_SECONDS)
        except urllib.error.HTTPError:
            pass  # the server answered; good enough
        except Exception as e:  # noqa: BLE001 - a probe must never crash a run
            reason = getattr(e, "reason", e)
            # Only "nobody is listening" (refused) and "nobody answers"
            # (timeout) mean dead. A reset or malformed reply still proves
            # a listener exists; the real request surfaces the real error.
            if isinstance(reason, (ConnectionRefusedError, TimeoutError,
                                   socket.timeout)):
                raise AdapterError(
                    f"Adapter {self.name!r}: local endpoint {base_url!r} is not "
                    f"answering ({reason}). Start the server or check the "
                    "URL/port before running the mission.") from e
            # Any other failure while probing means something IS listening;
            # let the real request surface the actual error.

    def resolve_config(self, model: str | None = None) -> dict[str, Any]:
        """Resolve env-var config per the registry; fail fast and clearly."""
        spec = self.spec
        base_url = (os.environ.get(spec["base_url_env"], "")
                    if spec["base_url_env"] else "") or spec["default_base_url"] or ""
        base_url = base_url.rstrip("/")
        key = (os.environ.get(spec["key_env"], "") if spec["key_env"] else "")
        resolved_model = (model
                          or (os.environ.get(spec["model_env"], "")
                              if spec["model_env"] else "")
                          or spec["default_model"] or None)
        is_local = _is_local(base_url)
        needs_key = spec["requires_key"] and not is_local
        # The mock port is fully offline; every live port needs an endpoint.
        if spec["kind"] != "mock" and not base_url:
            raise AdapterError(
                f"Adapter {self.name!r} needs {spec['base_url_env']} (or a "
                "default base URL); none configured.")
        if needs_key and not key:
            raise AdapterError(
                f"Adapter {self.name!r} needs {spec['key_env']} set for "
                f"remote endpoint {base_url!r}. Env-var keys only; never "
                "paste tokens into mission specs or chat. For a free offline "
                "dry run, use --adapter mock.")
        # OpenClaw's gateway routes to the configured agent, so it needs no
        # model; every other live port does (fail fast, not mid-pipeline).
        if spec.get("model_required", True) and spec["kind"] != "mock" \
                and not resolved_model:
            raise AdapterError(
                f"Adapter {self.name!r} has no model: set "
                f"{spec['model_env'] or 'the mission spec model field'} "
                "or a default model.")
        return {"base_url": base_url, "api_key": key, "model": resolved_model,
                "is_local": is_local}

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        raise NotImplementedError


class MockPort(ModelPort):
    """Offline port so the whole pipeline runs without keys or network."""

    kind = "mock"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        text = json.dumps({
            "summary": "Mock stage complete (ModelPort seam).",
            "verdict": "GO",
            "passed": True,
            "tests_passed": True,
            "findings": [],
            "decisions": [],
            "challenges": [],
            "artifacts": [],
        })
        return text, _usage(0, 0, cfg["model"])


class OpenAICompatPort(ModelPort):
    """OpenAI Chat Completions wire format.

    One transport for: mistral, openai, openrouter, openai-compat, qwen, deepseek, glm, kimi and
    OpenClaw's gateway endpoint. Differences are pure configuration
    (base URL, env-var names, default model) carried by the registry.
    """

    kind = "openai"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        self._preflight(cfg["base_url"])
        body = {
            "model": cfg["model"],
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        temperature = self.spec.get("temperature", 0.2)
        if temperature is not None:
            body["temperature"] = temperature
        # A cap for backends that have none of their own, so one step cannot
        # run for many minutes.
        limit = os.environ.get("LEAGUE_MAX_TOKENS", "").strip()
        if limit.isdigit() and int(limit):
            body["max_completion_tokens" if self.name == "openai"
                 else "max_tokens"] = int(limit)
        if cfg["model"] is None:
            del body["model"]  # OpenClaw gateway: routing, not model ids
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        url = f"{cfg['base_url']}/chat/completions"
        label = f"adapter {self.name!r}"
        if streaming_enabled():
            body["stream"] = True
            if self.spec.get("stream_usage"):
                # These services count tokens in a stream only when asked.
                body["stream_options"] = {"include_usage": True}
            text, usage = self.pacer.post_stream(
                url, body, headers, timeout=_timeout_for(cfg["base_url"]),
                label=label, sse=True, extract=self._stream_extract)
            return text, self._norm_usage(usage, cfg["model"])
        payload = self.pacer.post_json(
            url, body, headers,
            timeout=_timeout_for(cfg["base_url"]), label=label)
        try:
            content = payload["choices"][0]["message"].get("content")
            usage = payload.get("usage") or {}
        except (KeyError, IndexError) as e:
            raise AdapterError(
                f"Unexpected {self.name} response shape: {e}") from e
        return (extract_text(content),
                _usage(usage.get("prompt_tokens"), usage.get("completion_tokens"),
                       cfg["model"]))

    @staticmethod
    def _stream_extract(chunk: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """OpenAI-compat SSE chunk -> (text piece, usage update)."""
        piece = ""
        try:
            piece = chunk["choices"][0]["delta"].get("content") or ""
            if isinstance(piece, list):
                # Reasoning models stream typed parts: keep the text, drop
                # the thinking. No strip here, a chunk may start mid-sentence.
                piece = "".join(p.get("text") or "" for p in piece
                                if isinstance(p, dict) and p.get("type") == "text")
        except (KeyError, IndexError, TypeError, AttributeError):
            pass  # role-only or usage-only chunks carry no text
        usage_update = {
            "input_tokens": chunk.get("usage", {}).get("prompt_tokens")
                if isinstance(chunk.get("usage"), dict) else None,
            "output_tokens": chunk.get("usage", {}).get("completion_tokens")
                if isinstance(chunk.get("usage"), dict) else None,
        }
        return piece, usage_update

    @staticmethod
    def _norm_usage(usage: dict[str, Any], model: str | None) -> dict[str, Any]:
        return _usage(usage.get("input_tokens"), usage.get("output_tokens"), model)


class MistralAgentsPort(OpenAICompatPort):
    """Mistral Agents API - the wire behind the official SDK's
    client.agents.complete().

    POST /v1/agents/completions with {"agent_id", "messages", ...}. The
    response is the chat.completion shape (choices[0].message.content,
    usage.prompt_tokens/completion_tokens) and streaming is the same SSE
    choices-delta format, so the extractors are inherited unchanged. The
    agent's instructions, tools and connectors live on the agent itself
    (console.mistral.ai or the Agents API); this port supplies only the
    messages, keeping the harness a stateless stage runner.
    """

    kind = "mistral-agents"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        self._preflight(cfg["base_url"])
        body = {
            "agent_id": cfg["model"],  # the resolved "model" is the agent id
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
        }
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        url = f"{cfg['base_url']}/agents/completions"
        label = f"adapter {self.name!r}"
        if streaming_enabled():
            body["stream"] = True
            text, usage = self.pacer.post_stream(
                url, body, headers, timeout=_timeout_for(cfg["base_url"]),
                label=label, sse=True, extract=self._stream_extract)
            return text, self._norm_usage(usage, cfg["model"])
        payload = self.pacer.post_json(
            url, body, headers,
            timeout=_timeout_for(cfg["base_url"]), label=label)
        try:
            content = payload["choices"][0]["message"].get("content")
            usage = payload.get("usage") or {}
        except (KeyError, IndexError) as e:
            raise AdapterError(
                f"Unexpected {self.name} response shape: {e}") from e
        return (extract_text(content),
                _usage(usage.get("prompt_tokens"), usage.get("completion_tokens"),
                       cfg["model"]))


# The output limit covers Claude's thinking as well as the answer. Requests
# that do not stream stay lower, so they finish within the timeout.
ANTHROPIC_MAX_TOKENS = 64000
ANTHROPIC_MAX_TOKENS_NO_STREAM = 16000

# Models whose declined requests the API can re-run on another Claude model.
ANTHROPIC_FALLBACK_MODELS = ("claude-opus-5", "claude-fable-5",
                             "claude-sonnet-5-5", "claude-sonnet-5-6")
ANTHROPIC_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicPort(ModelPort):
    """Anthropic Messages API (own wire format).

    No temperature is sent: current Claude models reject it.
    """

    kind = "anthropic"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        self._preflight(cfg["base_url"])
        body = {
            "model": cfg["model"],
            "max_tokens": (ANTHROPIC_MAX_TOKENS if streaming_enabled()
                           else ANTHROPIC_MAX_TOKENS_NO_STREAM),
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": cfg["api_key"],
            "anthropic-version": "2023-06-01",
        }
        if cfg["model"].startswith(ANTHROPIC_FALLBACK_MODELS):
            body["fallbacks"] = "default"
            headers["anthropic-beta"] = ANTHROPIC_FALLBACK_BETA
        url = f"{cfg['base_url']}/messages"
        label = f"adapter {self.name!r}"
        if streaming_enabled():
            body["stream"] = True
            text, usage = self.pacer.post_stream(
                url, body, headers, timeout=_timeout_for(cfg["base_url"]),
                label=label, sse=True, extract=self._stream_extract)
            self._check_stop(usage.get("stop_reason"))
            return (text,
                    _usage(usage.get("input_tokens"),
                            usage.get("output_tokens"), cfg["model"]))
        payload = self.pacer.post_json(
            url, body, headers,
            timeout=_timeout_for(cfg["base_url"]), label=label)
        try:
            parts = payload["content"]
            usage = payload.get("usage") or {}
        except (KeyError, TypeError) as e:
            raise AdapterError(
                f"Unexpected {self.name} response shape: {e}") from e
        self._check_stop(payload.get("stop_reason"))
        text = "\n".join(p.get("text", "") for p in parts
                         if isinstance(p, dict) and p.get("type") == "text").strip()
        return (text,
                _usage(usage.get("input_tokens"), usage.get("output_tokens"),
                       cfg["model"]))

    def _check_stop(self, reason: str | None) -> None:
        """An unfinished or declined reply is an error, never an answer."""
        if reason == "refusal":
            raise AdapterError(
                f"adapter {self.name!r}: Claude declined this request.")
        if reason == "max_tokens":
            raise AdapterError(
                f"adapter {self.name!r}: the reply was cut off at the output "
                "limit. Split the stage into smaller ones.")

    @staticmethod
    def _stream_extract(event: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Anthropic SSE event -> (text piece, usage and stop reason update)."""
        if event.get("type") == "error":
            err = event.get("error") or {}
            raise AdapterError(
                f"Claude stopped mid-reply: {err.get('type')}: {err.get('message')}")
        piece = ""
        if event.get("type") == "content_block_delta":
            piece = (event.get("delta") or {}).get("text") or ""
        usage_update: dict[str, Any] = {}
        if event.get("type") in ("message_start", "message_delta"):
            u = (event.get("message") or {}).get("usage") or event.get("usage") or {}
            # message_delta may carry only the output count: a missing field
            # must not erase the input count from message_start.
            usage_update = {k: u[k] for k in ("input_tokens", "output_tokens")
                            if u.get(k) is not None}
            reason = (event.get("delta") or {}).get("stop_reason")
            if reason:
                usage_update["stop_reason"] = reason
        return piece, usage_update


class GooglePort(ModelPort):
    """Google Gemini generateContent wire format."""

    kind = "google"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        self._preflight(cfg["base_url"])
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
        # The key travels in a header: addresses end up in logs.
        headers = {"Content-Type": "application/json",
                   "x-goog-api-key": cfg["api_key"]}
        label = f"adapter {self.name!r}"
        if streaming_enabled():
            url = (f"{cfg['base_url']}/models/{cfg['model']}:streamGenerateContent"
                   "?alt=sse")
            text, usage = self.pacer.post_stream(
                url, body, headers, timeout=_timeout_for(cfg["base_url"]),
                label=label, sse=True, extract=self._stream_extract)
            return (text,
                    self._norm_usage(usage, cfg["model"]))
        url = f"{cfg['base_url']}/models/{cfg['model']}:generateContent"
        payload = self.pacer.post_json(url, body, headers,
                                       timeout=_timeout_for(cfg["base_url"]),
                                       label=label)
        try:
            parts = payload["candidates"][0]["content"]["parts"]
            usage = payload.get("usageMetadata") or {}
        except (KeyError, IndexError, TypeError) as e:
            raise AdapterError(
                f"Unexpected {self.name} response shape: {e}") from e
        text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        return (text,
                self._norm_usage(usage, cfg["model"]))

    @staticmethod
    def _stream_extract(chunk: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Gemini streamGenerateContent SSE chunk -> (text piece, usage update)."""
        piece = ""
        try:
            piece = "".join(p.get("text", "") for p in
                            chunk["candidates"][0]["content"]["parts"]
                            if isinstance(p, dict))
        except (KeyError, IndexError, TypeError):
            pass
        usage_update: dict[str, Any] = {}
        if chunk.get("usageMetadata"):
            usage_update = {k: v for k, v in chunk["usageMetadata"].items()
                            if v is not None}
        return piece, usage_update

    @staticmethod
    def _norm_usage(usage: dict[str, Any], model: str | None) -> dict[str, Any]:
        """Gemini counts its thinking apart from the answer; both are billed
        as output."""
        return _usage(usage.get("promptTokenCount"),
                      (usage.get("candidatesTokenCount") or 0)
                      + (usage.get("thoughtsTokenCount") or 0), model)


class OllamaPort(ModelPort):
    """Ollama native /api/chat (dedicated adapter, no key, localhost default)."""

    kind = "ollama"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        self._preflight(cfg["base_url"])
        body = {
            "model": cfg["model"],
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": streaming_enabled(),
        }
        if body["stream"]:
            # Ollama streams NDJSON (one JSON object per line), not SSE.
            text, usage = self.pacer.post_stream(
                f"{cfg['base_url']}/api/chat", body,
                {"Content-Type": "application/json"},
                timeout=_timeout_for(cfg["base_url"]),
                label="adapter 'ollama'", sse=False,
                extract=self._stream_extract)
            return (text,
                    _usage(usage.get("prompt_eval_count"),
                            usage.get("eval_count"), cfg["model"]))
        payload = self.pacer.post_json(
            f"{cfg['base_url']}/api/chat", body,
            {"Content-Type": "application/json"},
            timeout=_timeout_for(cfg["base_url"]), label="adapter 'ollama'")
        try:
            text = payload["message"]["content"]
        except (KeyError, TypeError) as e:
            raise AdapterError(f"Unexpected ollama response shape: {e}") from e
        return (extract_text(text),
                _usage(payload.get("prompt_eval_count"), payload.get("eval_count"),
                       cfg["model"]))

    @staticmethod
    def _stream_extract(chunk: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Ollama NDJSON chunk -> (text piece, usage update)."""
        msg = chunk.get("message") or {}
        piece = msg.get("content") or ""
        usage_update: dict[str, Any] = {}
        if chunk.get("done"):
            usage_update = {
                "prompt_eval_count": chunk.get("prompt_eval_count"),
                "eval_count": chunk.get("eval_count"),
            }
        return piece, usage_update


_PORT_CLASSES: dict[str, type[ModelPort]] = {
    "mock": MockPort,
    "openai": OpenAICompatPort,
    "mistral-agents": MistralAgentsPort,
    "anthropic": AnthropicPort,
    "google": GooglePort,
    "ollama": OllamaPort,
}


def build_port(name: str, min_interval_seconds: float = 1.0,
               max_retries: int = 5) -> ModelPort:
    """Construct the port for a named adapter, with fail-fast validation."""
    if name not in ADAPTER_REGISTRY:
        raise AdapterError(
            f"Unknown adapter {name!r}. Valid: {sorted(ADAPTER_REGISTRY)}.")
    port = _PORT_CLASSES[ADAPTER_REGISTRY[name]["kind"]](name)
    port.pacer = Pacer(min_interval_seconds, max_retries)
    return port


def list_adapters() -> list[dict[str, Any]]:
    """Human-readable registry dump for docs and the coming config UI."""
    return [
        {
            "adapter": name,
            "kind": spec["kind"],
            "open_source_local": spec["open_source_local"],
            "key_env": spec["key_env"],
            "base_url_env": spec["base_url_env"],
            "default_base_url": spec["default_base_url"],
            "default_model": spec["default_model"],
            "notes": spec["notes"],
        }
        for name, spec in ADAPTER_REGISTRY.items()
    ]
