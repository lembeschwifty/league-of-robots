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
(Ollama, OpenClaw, a local vLLM) never require a key, and use a shorter
timeout: a local endpoint that is not answering should fail fast instead
of burning the remote-endpoint retry budget.

Designations (owner's decision, Nov 2026): ollama, openai-compat, openclaw,
qwen, deepseek, glm and kimi are the open-source / local-model routes.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any


class AdapterError(Exception):
    """Raised when an adapter cannot be resolved or a port fails."""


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
    "anthropic": {
        "kind": "anthropic",
        "requires_key": True,
        "open_source_local": False,
        "base_url_env": "ANTHROPIC_BASE_URL",
        "key_env": "ANTHROPIC_API_KEY",
        "model_env": "ANTHROPIC_MODEL",
        "default_base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-4-5",
        "notes": "Anthropic Messages API (own wire format).",
    },
    "google": {
        "kind": "google",
        "requires_key": True,
        "open_source_local": False,
        "base_url_env": "GOOGLE_BASE_URL",
        "key_env": "GEMINI_API_KEY",
        "model_env": "GOOGLE_MODEL",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-2.5-flash",
        "notes": "Google Gemini API (generateContent wire format).",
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
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "notes": "DeepSeek via its OpenAI-compatible API.",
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

REMOTE_TIMEOUT_SECONDS = 240
LOCAL_TIMEOUT_SECONDS = 30  # a silent local endpoint fails fast, not in minutes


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

class Pacer:
    """Minimum interval between requests (owner's pace-and-space preference).

    Backoff for 429/5xx is exponential and capped; never hammer an API.
    """

    def __init__(self, min_interval_seconds: float = 1.0, max_retries: int = 5):
        self.min_interval = min_interval_seconds
        self.max_retries = max_retries
        self._last_call = 0.0

    def pace(self) -> None:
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
                if e.code in (429, 500, 502, 503):
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                raise AdapterError(
                    f"{label} HTTP {e.code}: {e.read().decode()[:400]}") from e
            except (TimeoutError, OSError) as e:
                if attempt < self.max_retries:
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                raise AdapterError(f"{label} timed out: {e}") from e
        raise AdapterError(
            f"{label} still failing after {self.max_retries} attempts")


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
                "paste tokens into mission specs or chat.")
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

    One transport for: mistral, openai-compat, qwen, deepseek, glm, kimi and
    OpenClaw's gateway endpoint. Differences are pure configuration
    (base URL, env-var names, default model) carried by the registry.
    """

    kind = "openai"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        body = {
            "model": cfg["model"],
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
        }
        if cfg["model"] is None:
            del body["model"]  # OpenClaw gateway: routing, not model ids
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        payload = self.pacer.post_json(
            f"{cfg['base_url']}/chat/completions", body, headers,
            timeout=_timeout_for(cfg["base_url"]),
            label=f"adapter {self.name!r}")
        try:
            content = payload["choices"][0]["message"].get("content")
            usage = payload.get("usage") or {}
        except (KeyError, IndexError) as e:
            raise AdapterError(
                f"Unexpected {self.name} response shape: {e}") from e
        return (extract_text(content),
                _usage(usage.get("prompt_tokens"), usage.get("completion_tokens"),
                       cfg["model"]))


class AnthropicPort(ModelPort):
    """Anthropic Messages API (own wire format)."""

    kind = "anthropic"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        body = {
            "model": cfg["model"],
            "max_tokens": 8192,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
            "temperature": 0.2,
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": cfg["api_key"],
            "anthropic-version": "2023-06-01",
        }
        payload = self.pacer.post_json(
            f"{cfg['base_url']}/messages", body, headers,
            timeout=_timeout_for(cfg["base_url"]),
            label=f"adapter {self.name!r}")
        try:
            parts = payload["content"]
            usage = payload.get("usage") or {}
        except (KeyError, TypeError) as e:
            raise AdapterError(
                f"Unexpected {self.name} response shape: {e}") from e
        text = "\n".join(p.get("text", "") for p in parts
                         if isinstance(p, dict) and p.get("type") == "text").strip()
        return (text,
                _usage(usage.get("input_tokens"), usage.get("output_tokens"),
                       cfg["model"]))


class GooglePort(ModelPort):
    """Google Gemini generateContent wire format."""

    kind = "google"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
        url = (f"{cfg['base_url']}/models/{cfg['model']}:generateContent"
               f"?key={cfg['api_key']}")
        payload = self.pacer.post_json(url, body,
                                       {"Content-Type": "application/json"},
                                       timeout=_timeout_for(cfg["base_url"]),
                                       label=f"adapter {self.name!r}")
        try:
            parts = payload["candidates"][0]["content"]["parts"]
            usage = payload.get("usageMetadata") or {}
        except (KeyError, IndexError, TypeError) as e:
            raise AdapterError(
                f"Unexpected {self.name} response shape: {e}") from e
        text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        return (text,
                _usage(usage.get("promptTokenCount"),
                       usage.get("candidatesTokenCount"), cfg["model"]))


class OllamaPort(ModelPort):
    """Ollama native /api/chat (dedicated adapter, no key, localhost default)."""

    kind = "ollama"

    def complete(self, system_prompt: str, user_prompt: str,
                 model: str | None = None) -> tuple[str, dict[str, Any]]:
        cfg = self.resolve_config(model)
        body = {
            "model": cfg["model"],
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
        }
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


_PORT_CLASSES: dict[str, type[ModelPort]] = {
    "mock": MockPort,
    "openai": OpenAICompatPort,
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
