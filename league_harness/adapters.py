"""LLM adapters: prompt building, the output contract, and JSON parsing.

Two layers (ADR-010):

- model_ports.py owns the transport seam (wire format, auth, retries, usage
  normalization) behind one interface per provider family.
- adapters.py owns everything provider-independent: the stage prompt, the
  strict-JSON OUTPUT_CONTRACT, lenient parsing, and metered usage. This is
  StageAdapter, one class shared by every backend.

Both layers implement the same tiny interface used by the pipeline:

    run_stage(role, system_prompt, task, context, stage, model) -> dict

The returned dict is the stage output the gates evaluate. It is expected to
contain fields like `summary`, `verdict`, `passed`, plus a `decisions` list
(rationale entries recorded as ADRs) and a `challenges` list.
"""

import json
import os
import threading
from typing import Any

from .model_ports import (ADAPTER_REGISTRY, AdapterError, ModelPort,
                          build_port, extract_text)

__all__ = ["AdapterError", "OUTPUT_CONTRACT", "OUTPUT_CONTRACT_VERDICT",
           "DEFAULT_MOCK_SUMMARY", "MockAdapter", "StageAdapter",
           "MistralAdapter", "build_adapter"]


OUTPUT_CONTRACT = """\
Respond with ONLY a JSON object with these keys:
- "summary": string, what this stage produced (2-4 sentences)
- "verdict": one of "GO", "NO-GO", or "" when not applicable
- "passed": boolean, whether this stage's own checks passed (false when n/a)
- "tests_passed": boolean, only for test stages (true when n/a)
- "findings": list of strings, concrete findings or required fixes
- "decisions": list of {"id", "context", "options", "decision", "consequences"}
- "challenges": list of {"challenger", "challenged", "question", "answer", "outcome"}
- "artifacts": list of strings, files or deliverables produced
"""

# Compact contract for verdict-only roles (ADR-011): reviewer, security,
# qa, uat and tester stages produce a verdict plus the findings a bounce
# needs; decisions/challenges/artifacts are optional and may be omitted.
# The parser defaults every missing key, so a leaner answer is still valid.
OUTPUT_CONTRACT_VERDICT = """\
Respond with ONLY a JSON object with these keys:
- "summary": string, what this stage found (2-4 sentences)
- "verdict": one of "GO" or "NO-GO"
- "passed": boolean, whether this stage's own checks passed
- "tests_passed": boolean, only for test stages
- "findings": list of strings, concrete findings or required fixes
Optionally include "decisions", "challenges" and "artifacts" lists when they
genuinely apply; omit them otherwise. Be concise.
"""

VERDICT_ROLES = frozenset({"reviewer", "security", "qa", "uat", "tester"})

DEFAULT_MOCK_SUMMARY = {
    "architect": "Requirements clarified, design produced, acceptance criteria defined.",
    "implementer": "Feature implemented per the approved design; deviations: none.",
    "tester": "All acceptance-criteria tests written and passing.",
    "reviewer": "Code review clean: quality, correctness, maintainability all check out.",
    "security": "Audit clean: no vulnerable dependencies, injection risks, secrets or misconfigurations found.",
    "ux": "Interface meets usability and WCAG 2.2 AA checks.",
    "qa": "End-to-end verification of every reported feature complete.",
    "uat": "UAT complete: standard and edge-case user journeys pass with per-scenario verdicts.",
    "devops": "Release prepared: build and packaging verified, portable, deploy-ready pending sign-off.",
    "techwriter": "Documentation drafted and sufficiency checked.",
    "supervisor": "Pipeline coordinated; acceptance criteria tracked; no blockers.",
}


class MockAdapter:
    """Deterministic offline adapter so the whole pipeline runs without keys.

    Honors a mission spec's "simulate_failures": a list of
    {"stage": <name>, "times": <n>} directives: the named stage fails its
    gate the first N times it runs, then passes. Used to demonstrate and
    unit-test the bounce-back routing.
    """

    def __init__(self, simulate_failures: list[dict[str, Any]] | None = None):
        self.simulate_failures = {f["stage"]: int(f.get("times", 1))
                                  for f in (simulate_failures or [])}
        self.run_counts: dict[str, int] = {}
        self._lock = threading.Lock()  # safe under parallel groups (ADR-011)

    def run_stage(self, role: str, system_prompt: str, task: str,
                  context: dict[str, Any], stage: str,
                  model: str | None = None) -> dict[str, Any]:
        with self._lock:
            self.run_counts[stage] = self.run_counts.get(stage, 0) + 1
            count = self.run_counts[stage]
        failing = (stage in self.simulate_failures
                   and count <= self.simulate_failures[stage])
        output = {
            "role": role,
            "stage": stage,
            "summary": DEFAULT_MOCK_SUMMARY.get(role, "Stage complete."),
            "verdict": "NO-GO" if failing else "GO",
            "passed": not failing,
            "tests_passed": not failing,
            "findings": [f"Simulated failure #{count} injected by mission spec."] if failing else [],
            "decisions": [],
            "challenges": [],
            "artifacts": [],
            # Same usage shape as live adapters so cost accounting is
            # uniform across dry runs and live runs (metering, ADR-008).
            "usage": {"input_tokens": 0, "output_tokens": 0,
                      "model": "mock"},
        }
        return output


class StageAdapter:
    """Provider-independent adapter: composes a ModelPort, builds the stage
    prompt, enforces the output contract, parses leniently, meters usage.

    Every live backend (mistral, anthropic, google, ollama, openai-compat,
    openclaw, qwen, deepseek, glm, kimi) runs through this one class; only
    the port differs.
    """

    def __init__(self, port: ModelPort):
        self.port = port

    @property
    def name(self) -> str:
        return self.port.name

    def run_stage(self, role: str, system_prompt: str, task: str,
                  context: dict[str, Any], stage: str,
                  model: str | None = None) -> dict[str, Any]:
        # Compact context (ADR-011): the orchestrator curates and budgets the
        # context upstream; here we serialize compactly (no indent=2
        # whitespace, no mid-JSON blind slice that could cut a string and
        # suggest a broken structure to the model).
        outputs_json = json.dumps(context.get("outputs", {}),
                                  separators=(",", ":"), ensure_ascii=False)
        contract = (OUTPUT_CONTRACT_VERDICT if role in VERDICT_ROLES
                    else OUTPUT_CONTRACT)
        user_msg = (
            f"Mission: {context.get('mission', '(unnamed)')}\n"
            f"Stage: {stage}\n\nPrevious stage outputs:\n{outputs_json}\n\n"
            f"Task:\n{task}\n\n{contract}"
        )
        content, usage = self.port.complete(system_prompt, user_msg, model)
        output = self._parse(content, role, stage)
        # Metering (ADR-008): record actual token usage so the debrief can
        # report cost from data, not estimates. Ports normalize the shape.
        output["usage"] = {
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "model": usage["model"],
        }
        return output

    @staticmethod
    def _extract_text(content: Any) -> str:
        return extract_text(content)

    @staticmethod
    def _parse(content: str, role: str, stage: str) -> dict[str, Any]:
        text = content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
        try:
            output = json.loads(text)
        except json.JSONDecodeError as e:
            # Lenient fallback: never crash the pipeline on a chatty model.
            output = {
                "summary": content[:600],
                "verdict": "",
                "passed": None,
                "tests_passed": None,
                "findings": ["Model output was not valid JSON; raw output kept in summary."],
                "decisions": [],
                "challenges": [],
                "artifacts": [],
                "parse_error": str(e),
            }
        output.setdefault("summary", "")
        output.setdefault("verdict", "")
        output.setdefault("findings", [])
        output.setdefault("decisions", [])
        output.setdefault("challenges", [])
        output.setdefault("artifacts", [])
        output["role"] = role
        output["stage"] = stage
        return output


class MistralAdapter(StageAdapter):
    """The Mistral API adapter, kept as a named class for compatibility.

    Same wire behavior as v0.1-0.4 (chat/completions, Bearer auth, low
    temperature, exponential backoff, min-interval pacing): it is the
    OpenAI-compatible transport pointed at the Mistral registry entry.
    """

    def __init__(self, min_interval_seconds: float = 1.0, max_retries: int = 5):
        self.api_key = os.environ.get("MISTRAL_API_KEY")
        if not self.api_key:
            raise AdapterError(
                "MISTRAL_API_KEY is not set. Use the mock adapter for dry runs "
                "(no key required) or export your key."
            )
        super().__init__(build_port("mistral", min_interval_seconds, max_retries))


def build_adapter(config: dict[str, Any]) -> Any:
    """Route a mission spec's "adapter" field to an adapter instance.

    Mock needs no key. Every live adapter validates its env-var config
    (fail fast with a clear message) through its port's registry entry.
    """
    kind = config.get("adapter", "mock")
    if kind == "mock":
        return MockAdapter(config.get("simulate_failures", []))
    if kind not in ADAPTER_REGISTRY:
        raise AdapterError(
            f"Unknown adapter {kind!r}. Valid: {sorted(ADAPTER_REGISTRY)}.")
    # Fail fast on missing env config before any stage runs.
    build_port(kind).resolve_config(config.get("model"))
    return StageAdapter(build_port(kind))
