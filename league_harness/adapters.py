"""LLM adapters. Dry-run mock is the default; a Mistral API adapter is included.

Both adapters implement the same tiny interface used by the pipeline:

    run_stage(role, system_prompt, task, context) -> dict

The returned dict is the stage output the gates evaluate. It is expected to
contain fields like `summary`, `verdict`, `passed`, plus a `decisions` list
(rationale entries recorded as ADRs) and a `challenges` list.
"""

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any


class AdapterError(Exception):
    """Raised when an LLM adapter cannot complete a stage."""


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

    def run_stage(self, role: str, system_prompt: str, task: str,
                  context: dict[str, Any], stage: str,
                  model: str | None = None) -> dict[str, Any]:
        self.run_counts[stage] = self.run_counts.get(stage, 0) + 1
        failing = (stage in self.simulate_failures
                   and self.run_counts[stage] <= self.simulate_failures[stage])
        output = {
            "role": role,
            "stage": stage,
            "summary": DEFAULT_MOCK_SUMMARY.get(role, "Stage complete."),
            "verdict": "NO-GO" if failing else "GO",
            "passed": not failing,
            "tests_passed": not failing,
            "findings": [f"Simulated failure #{self.run_counts[stage]} injected by mission spec."] if failing else [],
            "decisions": [],
            "challenges": [],
            "artifacts": [],
            # Same usage shape as the mistral adapter so cost accounting is
            # uniform across dry runs and live runs (metering, ADR-008).
            "usage": {"input_tokens": 0, "output_tokens": 0,
                      "model": "mock"},
        }
        return output


class MistralAdapter:
    """Talks to the Mistral API (api.mistral.ai), OpenAI-compatible style.

    Config via environment (12-factor; no secrets in code):
      MISTRAL_API_KEY   - required
      MISTRAL_MODEL     - default "mistral-large-latest"
      MISTRAL_BASE_URL  - default "https://api.mistral.ai/v1"

    Pacing (the mission owner's standing preference, ADR-003): requests are spaced out
    with a minimum interval, and 429 rate-limit responses are retried with
    exponential backoff instead of hammering the API.
    """

    def __init__(self, min_interval_seconds: float = 1.0, max_retries: int = 5):
        self.api_key = os.environ.get("MISTRAL_API_KEY")
        if not self.api_key:
            raise AdapterError(
                "MISTRAL_API_KEY is not set. Use the mock adapter for dry runs "
                "(no key required) or export your key."
            )
        self.model = os.environ.get("MISTRAL_MODEL", "mistral-large-latest")
        self.base_url = os.environ.get("MISTRAL_BASE_URL", "https://api.mistral.ai/v1").rstrip("/")
        self.min_interval = min_interval_seconds
        self.max_retries = max_retries
        self._last_call = 0.0

    def _pace(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def run_stage(self, role: str, system_prompt: str, task: str,
                  context: dict[str, Any], stage: str,
                  model: str | None = None) -> dict[str, Any]:
        # Per-stage model tiering (ADR-008): a mission can route routine
        # stages to a cheap model and judgment stages to a stronger one.
        use_model = model or self.model
        user_msg = (
            f"Mission: {context.get('mission', '(unnamed)')}\n"
            f"Stage: {stage}\n\nPrevious stage outputs:\n"
            f"{json.dumps(context.get('outputs', {}), indent=2)[:8000]}\n\n"
            f"Task:\n{task}\n\n{OUTPUT_CONTRACT}"
        )
        body = json.dumps({
            "model": use_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg},
            ],
            "temperature": 0.2,
        }).encode("utf-8")

        for attempt in range(1, self.max_retries + 1):
            self._pace()
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=body,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=240) as resp:
                    payload = json.load(resp)
                content = self._extract_text(payload["choices"][0]["message"].get("content"))
                output = self._parse(content, role, stage)
                # Metering (ADR-008): record actual token usage so the
                # debrief can report cost from data, not estimates.
                usage = payload.get("usage") or {}
                output["usage"] = {
                    "input_tokens": int(usage.get("prompt_tokens", 0) or 0),
                    "output_tokens": int(usage.get("completion_tokens", 0) or 0),
                    "model": use_model,
                }
                return output
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503):
                    backoff = min(30.0, 2.0 ** attempt)
                    time.sleep(backoff)
                    continue
                raise AdapterError(f"Mistral API HTTP {e.code}: {e.read().decode()[:400]}") from e
            except (TimeoutError, OSError) as e:
                # Socket read timeouts / transient network faults are retryable.
                if attempt < self.max_retries:
                    time.sleep(min(30.0, 2.0 ** attempt))
                    continue
                raise AdapterError(f"Mistral API timed out at stage {stage!r}: {e}") from e
            except (KeyError, IndexError) as e:
                raise AdapterError(f"Unexpected Mistral API response shape: {e}") from e
        raise AdapterError(f"Mistral API still failing after {self.max_retries} attempts (stage {stage})")

    @staticmethod
    def _extract_text(content: Any) -> str:
        """Normalize message content to plain text.

        Reasoning models return content as a list of typed parts
        ({"type": "thinking", ...}, {"type": "text", "text": ...});
        plain models return a string. Keep only the final text parts and
        discard thinking blocks: gates judge the answer, not the scratchpad.
        """
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "\n".join(
                part.get("text", "") for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ).strip()
        return str(content)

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


def build_adapter(config: dict[str, Any]) -> Any:
    kind = config.get("adapter", "mock")
    if kind == "mock":
        return MockAdapter(config.get("simulate_failures", []))
    if kind == "mistral":
        return MistralAdapter()
    raise AdapterError(f"Unknown adapter {kind!r}. Valid: 'mock', 'mistral'.")
