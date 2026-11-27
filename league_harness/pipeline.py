"""The orchestrator: sequences stages, enforces gates, bounces failures back.

This is the heart of the harness (see docs/architecture.md). Gates are
declarative and stages are pluggable: a mission spec can reorder or skip
League roles without touching this code (ADR-001).
"""

import json
import re
from typing import Any, Callable

from .adapters import AdapterError, build_adapter
from .agents import system_prompt
from .gates import evaluate_gate, GateError, validate_gates
from .state import MissionState

DEFAULT_PIPELINE = [
    {"name": "architect",  "role": "architect",  "gate": None},
    {"name": "implementer", "role": "implementer",
     "gate": {"type": "always"}},
    {"name": "test",       "role": "tester",
     "gate": {"type": "require_flag", "flag": "tests_passed", "bounce_to": "implementer"}},
    {"name": "review",     "role": "reviewer",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "implementer"}},
    {"name": "security",   "role": "security",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "implementer"}},
    {"name": "qa",         "role": "qa",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "architect"}},
    {"name": "uat",       "role": "uat",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "implementer"}},
    {"name": "release-prep", "role": "devops", "gate": None},
    {"name": "final-gate", "role": "owner",
     "gate": {"type": "human", "prompt": "Release the mission deliverables?"}},
    {"name": "debrief",   "role": "supervisor",
     "task": "Convene the post-deployment debrief: (1) end-to-end mission review, "
             "(2) issues found and how they were solved, (3) total cost to deploy the "
             "app (compute, external services, paid APIs/infra, manual effort), and "
             "(4) recommendations for future features and improvements.",
     "gate": {"type": "always"}},
]


def load_mission(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        mission = json.load(f)
    _validate_mission(mission)
    return mission


def _validate_mission(mission: dict[str, Any]) -> None:
    for key in ("name", "description"):
        if not mission.get(key):
            raise ValueError(f"Mission spec missing required field: {key!r}")
    # Path-traversal guard: the mission name becomes a directory name (URL's audit).
    if not re.fullmatch(r"[\w][\w.-]{0,63}", mission["name"]):
        raise ValueError(
            "Mission name must be 1-64 chars of letters, digits, '_', '-', '.' "
            f"and cannot start with a dot/slash; got: {mission['name']!r}"
        )
    stages = mission.get("stages") or DEFAULT_PIPELINE
    names = [s.get("name") for s in stages]
    if len(names) != len(set(names)):
        raise ValueError(f"Duplicate stage names in mission: {names}")
    for s in stages:
        if not s.get("name") or not s.get("role"):
            raise ValueError(f"Every stage needs a name and a role; got: {s}")
    validate_gates(stages)


class Pipeline:
    def __init__(self, mission: dict[str, Any], run_dir: str,
                 human_gate_handler: Callable[[str, str], bool]):
        self.mission = mission
        self.stages = mission.get("stages") or DEFAULT_PIPELINE
        self.adapter = build_adapter(mission)
        self.max_iterations = int(mission.get("max_iterations", 3))
        self.state = MissionState(mission["name"], run_dir)
        self.human_gate = human_gate_handler
        self.outputs: dict[str, Any] = {}

    def run(self) -> dict[str, Any]:
        """Run the mission to completion, a blocking sign-off, or a bounce limit."""
        for stage in self.stages:
            result = self._run_stage_with_bounces(stage)
            if result["status"] != "passed":
                self.state.finalize(f"blocked:{stage['name']}")
                return result
        self.state.finalize("complete")
        return {"status": "complete", "stage": None, "output": None}

    def _run_stage_with_bounces(self, stage: dict[str, Any]) -> dict[str, Any]:
        attempts = 0
        feedback = None
        while True:
            attempts += 1
            if attempts > self.max_iterations:
                return {"status": "blocked", "stage": stage["name"],
                        "reason": f"max_iterations ({self.max_iterations}) exceeded at stage {stage['name']!r}"}
            output = self._run_stage(stage, feedback)
            self.outputs[stage["name"]] = output
            self.state.record_stage({
                "stage": stage["name"], "role": stage["role"],
                "attempt": attempts, "output": output,
            })
            self._record_paper_trail(output)

            gate = stage.get("gate")
            if gate and gate.get("type") == "human":
                question = f"[{stage['name']}] {gate.get('prompt', 'Approve?')}"
                if not self.human_gate(question, self._status_summary()):
                    return {"status": "blocked", "stage": stage["name"],
                            "reason": "human gate: sign-off not given"}
                return {"status": "passed", "stage": stage["name"], "output": output}

            passed, reason = evaluate_gate(gate, output)
            if passed:
                return {"status": "passed", "stage": stage["name"], "output": output}

            bounce_to = (gate or {}).get("bounce_to")
            if bounce_to:
                feedback = (f"Gate FAILED at stage {stage['name']!r}: {reason}. "
                            f"Findings: {output.get('findings', [])}. "
                            f"Routing back to {bounce_to!r}.")
                # Jump to the bounce target immediately, then resume.
                target = next(s for s in self.stages if s["name"] == bounce_to)
                res = self._run_stage_with_bounces(target)
                if res["status"] != "passed":
                    return res
                feedback = None
                # Re-run this stage once more against the fixed output.
                continue
            return {"status": "blocked", "stage": stage["name"],
                    "reason": f"gate failed: {reason}"}

    def _run_stage(self, stage: dict[str, Any], feedback: str | None) -> dict[str, Any]:
        task = stage.get("task", self.mission["description"])
        if feedback:
            task = f"{task}\n\nPRIOR FEEDBACK TO ADDRESS:\n{feedback}"
        context = {"mission": self.mission["name"], "outputs": self.outputs}
        try:
            return self.adapter.run_stage(
                role=stage["role"], system_prompt=system_prompt(stage["role"]),
                task=task, context=context, stage=stage["name"],
            )
        except AdapterError as e:
            return {"role": stage["role"], "stage": stage["name"], "summary": str(e),
                    "verdict": "NO-GO", "passed": False, "tests_passed": False,
                    "findings": [str(e)], "decisions": [], "challenges": [],
                    "artifacts": [], "adapter_error": True}

    def _record_paper_trail(self, output: dict[str, Any]) -> None:
        for d in output.get("decisions", []):
            self.state.record_decision(
                d.get("id", "?"), d.get("context", ""), d.get("options", ""),
                d.get("decision", ""), d.get("consequences", ""))
        for c in output.get("challenges", []):
            self.state.record_challenge(
                c.get("challenger", "?"), c.get("challenged", "?"),
                c.get("question", ""), c.get("answer", ""), c.get("outcome", ""))

    def _status_summary(self) -> str:
        lines = [f"Mission: {self.mission['name']}"]
        for name, out in self.outputs.items():
            lines.append(f"- {name}: {out.get('summary', '')}")
        return "\n".join(lines)
