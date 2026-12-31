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

import copy
import json
import os
import threading
from typing import Any

from .chat import demo_messages, demo_reply
from .model_ports import (ADAPTER_REGISTRY, AdapterError, ModelPort,
                          build_port, context_chars, default_adapter,
                          extract_text, negotiate)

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
- "artifacts": list of strings, names of the files or deliverables produced
- "deliverable": string, the complete work product itself (the full design,
  the full source code with file names, the full release plan); later
  members work from this text, so never replace it with a description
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
genuinely apply; omit them otherwise. Test authors also include
"deliverable": string, the full test code. Be concise.
"""

VERDICT_ROLES = frozenset({"reviewer", "security", "qa", "uat", "tester",
                           "design-reviewer"})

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
    "council": "Council Brief issued: model and package recommendations for the next mission.",
    "supervisor": "Pipeline coordinated; acceptance criteria tracked; no blockers.",
}


class MockAdapter:
    """Deterministic offline adapter so the whole pipeline runs without keys.

    Honors a mission spec's "simulate_failures": a list of
    {"stage": <name>, "times": <n>} directives: the named stage fails its
    gate the first N times it runs, then passes. Used to demonstrate and
    unit-test the bounce-back routing.
    """

    name = "mock"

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
            "messages": demo_messages(role, task),  # read only when chat is on
        }
        return output

    def chat(self, role: str, system_prompt: str, prompt: str,
             model: str | None = None) -> tuple[str, dict[str, Any]]:
        return demo_reply(role, prompt), {"input_tokens": 0, "output_tokens": 0,
                                  "model": "mock"}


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
        contract = (OUTPUT_CONTRACT_VERDICT if role in VERDICT_ROLES
                    else OUTPUT_CONTRACT)
        outputs = dict(context.get("outputs", {}))

        def user_msg_for(outs: dict[str, Any]) -> str:
            outputs_json = json.dumps(outs, separators=(",", ":"),
                                      ensure_ascii=False)
            return (f"Mission: {context.get('mission', '(unnamed)')}\n"
                    f"Stage: {stage}\n\nPrevious stage outputs:\n"
                    f"{outputs_json}\n\n"
                    f"Task:\n{task}\n\n{contract}")

        # Capability negotiation (ADR-012): the negotiated record rides on
        # the adapter (set in build_adapter); StageAdapters built directly
        # over a stub port in tests degrade gracefully to the env-negotiated
        # budget without touching the port. Env config is already validated
        # fail-fast at build time, so this never hits the network.
        caps = getattr(self, "capabilities", None) or {
            "context_chars": context_chars()}
        user_msg = user_msg_for(outputs)
        degraded_actions: list[str] = []
        if len(user_msg) > caps["context_chars"]:
            # Explicit degraded mode (ADR-012): chunk oversized entries
            # first, drop older stages only when nothing chunkable remains.
            # Deep copy before mutating: chunking rewrites nested entries,
            # and the caller's context (and the pipeline's own output
            # records) must never be corrupted by the degraded view.
            outputs = copy.deepcopy(outputs)
            outputs, user_msg, degraded_actions = self._fit_context(
                outputs, user_msg_for, caps["context_chars"])

        content, usage = self.port.complete(system_prompt, user_msg, model)
        output = self._parse(content, role, stage)
        json_bounced = False
        if "parse_error" in output:
            # JSON bounce-back (ADR-012): one retry carrying everything the
            # first attempt saw (the same prompt, degraded view included)
            # plus the rejection and the raw reply, so a chatty or weak
            # backend gets one clean chance to correct itself before the
            # lenient fallback marks the stage.
            rejection = (
                f"\n\n---\nYour previous reply was NOT valid JSON "
                f"(error: {output['parse_error']}).\nYour reply was:\n"
                f"<<<\n{content}\n>>>\n"
                "Respond again with ONLY the JSON object per the contract. "
                "No prose, no code fences, no trailing commas.")
            content2, usage2 = self.port.complete(
                system_prompt, user_msg + rejection, model)
            output2 = self._parse(content2, role, stage)
            # Honest metering (ADR-008): the bounce-back is a real call;
            # both attempts are summed, not hidden.
            usage = {
                "input_tokens": (usage["input_tokens"]
                                 + usage2["input_tokens"]),
                "output_tokens": (usage["output_tokens"]
                                  + usage2["output_tokens"]),
                "model": usage2["model"],
            }
            if "parse_error" in output2:
                output2["degraded"] = True
            else:
                json_bounced = True
            output = output2
        # Metering (ADR-008): record actual token usage so the debrief can
        # report cost from data, not estimates. Ports normalize the shape.
        output["usage"] = {
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "model": usage["model"],
        }
        if degraded_actions:
            output["context_degraded"] = True
            output["context_actions"] = degraded_actions
        if json_bounced:
            output["json_bounced"] = True
        return output

    def chat(self, role: str, system_prompt: str, prompt: str,
             model: str | None = None) -> tuple[str, dict[str, Any]]:
        """One turn in the team chat (ADR-022): the raw reply and its usage."""
        return self.port.complete(system_prompt, prompt, model)

    def _fit_context(self, outputs: dict[str, Any],
                     user_msg_for: Any, budget: int
                     ) -> tuple[dict[str, Any], str, list[str]]:
        """Explicit degraded mode (ADR-012): fit the assembled prompt into
        the negotiated context budget. An oversized entry is chunked once
        (head + tail + an honest marker); if it is STILL oversized, or once
        nothing chunkable remains, older stages drop out first. Every
        action is recorded so the paper trail shows what the model did
        not see. The chunk-once rule matters: a chunked entry keeps enough
        substance to stay large, so re-chunking it would loop forever
        (caught by the test suite hanging on the first cut).
        """
        actions: list[str] = []
        chunked: set[str] = set()
        user_msg = user_msg_for(outputs)
        while len(user_msg) > budget and outputs:
            sizes = sorted(
                (len(json.dumps({k: outputs[k]}, separators=(",", ":"),
                                ensure_ascii=False)), k)
                for k in outputs)
            size, biggest = sizes[-1]
            if size > 2000 and biggest not in chunked:
                val = outputs[biggest]
                if isinstance(val, str) and len(val) > 2000:
                    outputs[biggest] = (
                        val[:1500]
                        + f"\n[...context chunked: {len(val)} -> 2500 "
                          f"chars (ADR-012)...]\n"
                        + val[-1000:])
                    chunked.add(biggest)
                    actions.append(f"chunked {biggest}")
                elif isinstance(val, dict):
                    did = False
                    for fk, fv in val.items():
                        if isinstance(fv, str) and len(fv) > 2000:
                            val[fk] = (
                                fv[:1500]
                                + f"\n[...context chunked: {len(fv)} -> "
                                  f"2500 chars (ADR-012)...]\n"
                                + fv[-1000:])
                            did = True
                    chunked.add(biggest)
                    if did:
                        actions.append(f"chunked {biggest}")
                    else:
                        # No chunkable field (e.g. all lists): drop it.
                        del outputs[biggest]
                        actions.append(f"dropped {biggest}")
                else:
                    del outputs[biggest]
                    actions.append(f"dropped {biggest}")
            elif size > 2000:
                # Already chunked and still the biggest offender: it goes.
                del outputs[biggest]
                actions.append(f"dropped {biggest}")
            else:
                oldest = next(iter(outputs))
                del outputs[oldest]
                actions.append(f"dropped {oldest}")
            user_msg = user_msg_for(outputs)
        return outputs, user_msg, actions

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
            if not isinstance(output, dict):
                raise ValueError("expected a JSON object, got a "
                                 f"{type(output).__name__}")
        except ValueError as e:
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
        output.setdefault("deliverable", "")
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

    A mission that names none gets the default, Claude (ADR-019).
    Mock needs no key. Every live adapter validates its env-var config
    (fail fast with a clear message) through its port's registry entry.
    """
    kind = config.get("adapter", default_adapter())
    if kind == "mock":
        adapter = MockAdapter(config.get("simulate_failures", []))
    elif kind not in ADAPTER_REGISTRY:
        raise AdapterError(
            f"Unknown adapter {kind!r}. Valid: {sorted(ADAPTER_REGISTRY)}.")
    else:
        # Fail fast on missing env config before any stage runs.
        build_port(kind).resolve_config(config.get("model"))
        adapter = StageAdapter(build_port(kind))
    # Capability negotiation (ADR-012): the record is negotiated once at
    # build time (validating the context budget fail-fast) and rides on
    # the adapter; the pipeline writes it into the paper trail.
    adapter.capabilities = negotiate(kind, config.get("model"))
    return adapter
