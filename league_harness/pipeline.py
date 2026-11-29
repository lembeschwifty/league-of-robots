"""The orchestrator: sequences stages, enforces gates, bounces failures back.

This is the heart of the harness (see docs/architecture.md). Gates are
declarative and stages are pluggable: a mission spec can reorder or skip
League roles without touching this code (ADR-001).

v0.3 adds cost controls (ADR-008): profile presets, per-stage model tiering,
trimmed stage context, resume from a prior run, and metered token usage
recorded with every stage output.

v0.5 adds memory and latency work (ADR-011): curated stage context (long
strings clamped, decisions/challenges stay in the paper trail), and
parallel groups — consecutive stages that judge the same work (review +
security) run concurrently with their gates merged.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .adapters import AdapterError, build_adapter
from .agents import (system_prompt, validate_customization,
                      VALID_ROLES, known_roles)
from .gates import evaluate_gate, GateError, validate_gates
from .state import MissionState

DEFAULT_CONTEXT_BUDGET = 4000

# Context curation clamps (ADR-011): the context the model receives is
# bounded field-by-field, never by slicing serialized JSON mid-string.
CONTEXT_STRING_CLAMP = 4000     # max chars for any single string field
CONTEXT_LIST_ITEMS = 10         # max list items carried in context

# Prototype-first standing order (ADR-009): before any production code is
# generated, the owner signs off on the mission's target interfaces and
# reviews a prototype. Mechanically enforced by the three stages below.
INTERFACE_SIGNOFF_TASK = (
    "Confirm the mission's declared target interfaces; nothing is built "
    "before this sign-off.")
PROTOTYPE_REVIEW_TASK = (
    "Review the delivered prototype for initial approval; the full build "
    "proceeds only on your GO.")
INTERFACE_SIGNOFF_PROMPT = (
    "Mission targets: {interfaces}. Sign off on these interfaces "
    "(UI / CLI / both) before any code is generated?")
PROTOTYPE_TASK = (
    "Deliver a prototype of this mission for the owner's initial review "
    "BEFORE the full build. For each declared interface, produce the "
    "appropriate prototype: a wireframe or mockup for UI, a mock dry-run or "
    "simulated behavior for CLI, both when both are declared. This is a "
    "prototype, not production code: the full build only starts after the "
    "prototype review approves it."
)
PROTOTYPE_REVIEW_PROMPT = (
    "The prototype ({interfaces}) is ready for initial review. Approve to "
    "proceed to the full build?")

DEBRIEF_TASK = (
    "Convene the post-deployment debrief: (1) end-to-end mission review, "
    "(2) issues found and how they were solved, (3) total cost to deploy the "
    "app (compute, external services, paid APIs/infra, manual effort; the "
    "metered LLM totals are in the run's cost block), and "
    "(4) recommendations for future features or improvements."
)

DEFAULT_PIPELINE = [
    {"name": "architect",  "role": "architect",  "gate": None},
    {"name": "interface-signoff", "role": "owner", "task": INTERFACE_SIGNOFF_TASK,
     "gate": {"type": "human", "prompt": INTERFACE_SIGNOFF_PROMPT}},
    {"name": "prototype", "role": "implementer",
     "task": PROTOTYPE_TASK, "gate": None},
    {"name": "prototype-review", "role": "owner", "task": PROTOTYPE_REVIEW_TASK,
     "gate": {"type": "human", "prompt": PROTOTYPE_REVIEW_PROMPT}},
    {"name": "implementer", "role": "implementer",
     "gate": {"type": "always"}},
    {"name": "test",       "role": "tester",
     "gate": {"type": "require_flag", "flag": "tests_passed", "bounce_to": "implementer"}},
    {"name": "review",     "role": "reviewer",
     "parallel_group": "audit",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "implementer"}},
    {"name": "security",   "role": "security",
     "parallel_group": "audit",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "implementer"}},
    {"name": "qa",         "role": "qa",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "architect"}},
    {"name": "uat",       "role": "uat",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "implementer"}},
    {"name": "release-prep", "role": "devops", "gate": None},
    {"name": "final-gate", "role": "owner",
     "gate": {"type": "human", "prompt": "Release the mission deliverables?"}},
    {"name": "debrief",   "role": "supervisor",
     "task": DEBRIEF_TASK,
     "gate": {"type": "always"}},
]

# Lite profile (ADR-008): for small missions where the full bench costs more
# than the work deserves. Review absorbs the security checklist, UAT and
# release prep fold into QA's end-to-end pass, and every quality verdict
# still gates before the human sign-off. Select with {"profile": "lite"}.
LITE_PIPELINE = [
    {"name": "architect", "role": "architect", "gate": None},
    {"name": "interface-signoff", "role": "owner", "task": INTERFACE_SIGNOFF_TASK,
     "gate": {"type": "human", "prompt": INTERFACE_SIGNOFF_PROMPT}},
    {"name": "prototype", "role": "implementer",
     "task": PROTOTYPE_TASK, "gate": None},
    {"name": "prototype-review", "role": "owner", "task": PROTOTYPE_REVIEW_TASK,
     "gate": {"type": "human", "prompt": PROTOTYPE_REVIEW_PROMPT}},
    {"name": "implementer", "role": "implementer", "gate": {"type": "always"}},
    {"name": "test", "role": "tester",
     "gate": {"type": "require_flag", "flag": "tests_passed", "bounce_to": "implementer"}},
    {"name": "review", "role": "reviewer",
     "task": "Review quality, correctness and maintainability, AND run the "
             "security checklist: dependencies, injection risks, authn/authz, "
             "secrets handling, misconfiguration. Verdict GO only when both the "
             "code review and the security audit are clean.",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "implementer"}},
    {"name": "qa", "role": "qa",
     "task": "Verify every reported feature end-to-end as a real user would "
             "(standard journey plus edge cases); confirm the release is packaged "
             "and portable. Verdict GO only when every feature verifies.",
     "gate": {"type": "require_verdict", "verdict": "GO", "bounce_to": "architect"}},
    {"name": "final-gate", "role": "owner",
     "gate": {"type": "human", "prompt": "Release the mission deliverables?"}},
    {"name": "debrief", "role": "supervisor",
     "task": DEBRIEF_TASK, "gate": {"type": "always"}},
]

PROFILES = {"full": DEFAULT_PIPELINE, "lite": LITE_PIPELINE}


def resolve_stages(mission: dict[str, Any]) -> list[dict[str, Any]]:
    """Pick the stage list: explicit stages win, then profile, then default."""
    if mission.get("stages"):
        return mission["stages"]
    profile = mission.get("profile", "full")
    if profile not in PROFILES:
        raise ValueError(
            f"Unknown profile {profile!r}. Valid profiles: {sorted(PROFILES)}. "
            "Alternatively list 'stages' explicitly.")
    return PROFILES[profile]


def load_mission(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        mission = json.load(f)
    _validate_mission(mission)
    return mission


def _validate_mission(mission: dict[str, Any]) -> None:
    for key in ("name", "description"):
        if not mission.get(key):
            raise ValueError(f"Mission spec missing required field: {key!r}")
    # Prototype-first standing order (ADR-009): every mission declares the
    # interfaces it targets; the interface sign-off gate presents them.
    interfaces = mission.get("interfaces")
    if not isinstance(interfaces, list) or not interfaces:
        raise ValueError(
            "Mission spec missing required field 'interfaces': declare which "
            "interfaces this build targets, e.g. [\"cli\"], [\"ui\"], or "
            "[\"ui\", \"cli\"].")
    bad = [i for i in interfaces if i not in ("ui", "cli")]
    if bad or len(set(interfaces)) != len(interfaces):
        raise ValueError(
            f"Invalid 'interfaces' {interfaces!r}: entries must be 'ui' and/or "
            "'cli', without duplicates.")
    # Path-traversal guard: the mission name becomes a directory name (URL's audit).
    if not re.fullmatch(r"[\w][\w.-]{0,63}", mission["name"]):
        raise ValueError(
            "Mission name must be 1-64 chars of letters, digits, '_', '-', '.' "
            f"and cannot start with a dot/slash; got: {mission['name']!r}"
        )
    if mission.get("stages") and mission.get("profile"):
        raise ValueError(
            "A mission spec cannot set both 'stages' and 'profile': "
            "explicit stages already define the pipeline.")
    # Mission-level customization (ADR-014): custom roles and extra
    # standing orders are validated up front, and every stage role must
    # be known before the run starts (fail fast instead of a mid-run KeyError).
    validate_customization(mission.get("roles"), mission.get("extra_orders"))
    _validate_stage_roles(mission)
    if "profile" in mission and mission["profile"] not in PROFILES:
        raise ValueError(
            f"Unknown profile {mission['profile']!r}. Valid: {sorted(PROFILES)}.")
    stages = resolve_stages(mission)
    names = [s.get("name") for s in stages]
    if len(names) != len(set(names)):
        raise ValueError(f"Duplicate stage names in mission: {names}")
    for s in stages:
        if not s.get("name") or not s.get("role"):
            raise ValueError(f"Every stage needs a name and a role; got: {s}")
    _validate_parallel_groups(stages)
    validate_gates(stages)


def _validate_stage_roles(mission: dict[str, Any]) -> None:
    """Every stage role must exist in the built-in roster or this mission's
    custom roles (ADR-014): unknown roles fail at validation, not mid-run."""
    stages = resolve_stages(mission)
    allowed = known_roles(mission.get("roles"))
    unknown = sorted({s.get("role") for s in stages} - allowed)
    if unknown:
        raise ValueError(
            f"Unknown roles in stages: {unknown}. Valid built-in roles: "
            f"{sorted(VALID_ROLES)}; add custom ones under the mission's "
            "'roles' key.")


def _validate_parallel_groups(stages: list[dict[str, Any]]) -> None:
    """Parallel groups (ADR-011): consecutive stages sharing
    "parallel_group" run concurrently, so their config must be safe:
    no human gates inside a group, and a shared bounce target so a merged
    failure routes deterministically. Groups must be contiguous.
    """
    seen_groups: set[str] = set()
    i = 0
    while i < len(stages):
        group_name = stages[i].get("parallel_group")
        if not group_name:
            i += 1
            continue
        if group_name in seen_groups:
            raise ValueError(
                f"parallel_group {group_name!r} appears in two separate "
                "blocks; a group must be contiguous.")
        seen_groups.add(group_name)
        group: list[dict[str, Any]] = []
        while i < len(stages) and stages[i].get("parallel_group") == group_name:
            group.append(stages[i])
            i += 1
        if len(group) < 2:
            raise ValueError(
                f"parallel_group {group_name!r} has a single member; remove "
                "the field or add a second concurrent stage.")
        bounce_targets = set()
        for s in group:
            gate = s.get("gate")
            if gate and gate.get("type") == "human":
                raise ValueError(
                    f"parallel_group {group_name!r} contains human gate "
                    f"{s['name']!r}: sign-off cannot be merged or run "
                    "concurrently.")
            if gate and gate.get("bounce_to"):
                bounce_targets.add(gate["bounce_to"])
        if len(bounce_targets) > 1:
            raise ValueError(
                f"parallel_group {group_name!r} members bounce to different "
                f"stages {sorted(bounce_targets)}; a merged failure needs one "
                "deterministic target.")


class Pipeline:
    def __init__(self, mission: dict[str, Any], run_dir: str,
                 human_gate_handler: Callable[[str, str], bool],
                 resume: bool = False):
        self.mission = mission
        self.stages = resolve_stages(mission)
        # Validation runs here too (not only in load_mission) so a pipeline
        # constructed directly from a dict gets the same fail-fast checks
        # (found by testing parallel-group validation, ADR-011).
        _validate_parallel_groups(self.stages)
        validate_gates(self.stages)
        validate_customization(mission.get("roles"), mission.get("extra_orders"))
        _validate_stage_roles(mission)
        self.adapter = build_adapter(mission)
        self.max_iterations = int(mission.get("max_iterations", 3))
        self.context_budget = int(mission.get("context_budget", DEFAULT_CONTEXT_BUDGET))
        self.state = MissionState(mission["name"], run_dir)
        self.human_gate = human_gate_handler
        self.outputs: dict[str, Any] = {}
        self._adapter_calls = 0
        if resume:
            self._seed_from_previous_run()

    def _seed_from_previous_run(self) -> None:
        """Resume support (ADR-008): reuse stages that already passed their
        gate in a prior run in the same run dir, so a blocked or interrupted
        mission replays only from the first unfinished stage. Human gates
        are never reused: sign-off is always re-asked.
        """
        previous = self.state.load_previous_stages()
        for stage in self.stages:
            gate = stage.get("gate")
            if gate and gate.get("type") == "human":
                break  # sign-off is always fresh; everything after re-runs
            outputs = [e["output"] for e in previous.get(stage["name"], [])]
            for out in outputs:
                try:
                    passed, _ = evaluate_gate(gate, out)
                except GateError:
                    passed = False
                if passed:
                    self.outputs[stage["name"]] = out
                    self.state.record_stage({
                        "stage": stage["name"], "role": stage["role"],
                        "attempt": 0, "output": out, "resumed": True,
                    })
                    break
            if stage["name"] not in self.outputs:
                break  # first unfinished stage: stop replaying

    def run(self) -> dict[str, Any]:
        """Run the mission to completion, a blocking sign-off, or a bounce limit."""
        # Capability negotiation (ADR-012): the negotiated record is the
        # first entry in the paper trail so a run's degraded stages can be
        # explained by what the backend actually declared. Resume ignores
        # it (no "output" key), so re-running a resumed mission just
        # re-negotiates and appends a fresh record.
        caps = getattr(self.adapter, "capabilities", None)
        if caps:
            self.state.record_stage({"stage": "capabilities", "role": "orchestrator",
                                     "attempt": 0, "capabilities": caps})
        i = 0
        while i < len(self.stages):
            stage = self.stages[i]
            group = self._collect_group(i)
            if len(group) > 1:
                i += len(group)
                # Skip a resumed group only when every member already passed.
                if all(self.outputs.get(s["name"]) is not None
                       and self._gate_already_passed(s) for s in group):
                    continue
                result = self._run_parallel_group(group)
                if result["status"] != "passed":
                    self.state.finalize(f"blocked:{result['stage']}")
                    return result
                continue
            i += 1
            if stage["name"] in self.outputs and self._gate_already_passed(stage):
                continue  # resumed stage: already passed, skip the adapter call
            result = self._run_stage_with_bounces(stage)
            if result["status"] != "passed":
                self.state.finalize(f"blocked:{stage['name']}")
                return result
        self.state.finalize("complete")
        return {"status": "complete", "stage": None, "output": None}

    def _collect_group(self, i: int) -> list[dict[str, Any]]:
        """Consecutive stages sharing this stage's parallel_group, if any."""
        name = self.stages[i].get("parallel_group")
        if not name:
            return [self.stages[i]]
        group = []
        while i < len(self.stages) and self.stages[i].get("parallel_group") == name:
            group.append(self.stages[i])
            i += 1
        return group

    def _run_parallel_group(self, group: list[dict[str, Any]]) -> dict[str, Any]:
        """Run a parallel group concurrently (ADR-011): the reviewer and the
        security auditor both judge the implementer's output, so they fire
        at the same time (paced by the shared Pacer), record both outputs,
        and their gates are merged — one failure feedback, one shared
        bounce target, re-run as a group up to max_iterations.
        """
        attempts = 0
        while True:
            attempts += 1
            if attempts > self.max_iterations:
                return {"status": "blocked", "stage": group[0]["name"],
                        "reason": f"max_iterations ({self.max_iterations}) exceeded at parallel group "
                                  f"({', '.join(s['name'] for s in group)})"}
            with ThreadPoolExecutor(max_workers=len(group)) as ex:
                outs = list(ex.map(lambda s: self._run_stage(s, None), group))
            for s, out in zip(group, outs):
                self.outputs[s["name"]] = out
                self.state.record_stage({
                    "stage": s["name"], "role": s["role"],
                    "attempt": attempts, "output": out,
                })
                self._record_paper_trail(out)
            failures = []
            for s, out in zip(group, outs):
                passed, reason = evaluate_gate(s.get("gate"), out)
                if not passed:
                    failures.append((s, out, reason))
            if not failures:
                return {"status": "passed", "stage": group[-1]["name"],
                        "output": outs[-1]}
            bounce_to = (failures[0][0].get("gate") or {}).get("bounce_to")
            if not bounce_to:
                return {"status": "blocked", "stage": failures[0][0]["name"],
                        "reason": f"gate failed: {failures[0][2]}"}
            findings = [f for _, out, _ in failures for f in out.get("findings", [])]
            feedback = (f"Parallel gates FAILED at "
                        f"{', '.join(s['name'] for s, _, _ in failures)}: "
                        + "; ".join(reason for _, _, reason in failures)
                        + f". Merged findings: {findings}. "
                        + f"Routing back to {bounce_to!r}.")
            target = next(s for s in self.stages if s["name"] == bounce_to)
            res = self._run_stage_with_bounces(target, feedback)
            if res["status"] != "passed":
                return res
            # Re-run the whole group against the fixed output.

    def _gate_already_passed(self, stage: dict[str, Any]) -> bool:
        gate = stage.get("gate")
        if gate and gate.get("type") == "human":
            return False  # sign-off is never carried over
        passed, _ = evaluate_gate(gate, self.outputs[stage["name"]])
        return passed

    def _run_stage_with_bounces(self, stage: dict[str, Any],
                                initial_feedback: str | None = None) -> dict[str, Any]:
        attempts = 0
        feedback = initial_feedback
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
                if "{interfaces}" in question:
                    # ADR-009: owner sign-off prompts can name the mission's
                    # declared interfaces so the owner signs off on what they
                    # see, not a generic question.
                    declared = ", ".join(self.mission.get("interfaces", [])) or "none"
                    question = question.replace("{interfaces}", declared)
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
        context = {"mission": self.mission["name"],
                   "outputs": self._trimmed_context()}
        self._adapter_calls += 1
        try:
            return self.adapter.run_stage(
                role=stage["role"], system_prompt=system_prompt(stage["role"],
                                              self.mission.get("roles"),
                                              self.mission.get("extra_orders")),
                task=task, context=context, stage=stage["name"],
                # Per-stage model tiering (ADR-008); mission-level model is
                # the default, env var the fallback inside the adapter.
                model=stage.get("model") or self.mission.get("model"),
            )
        except AdapterError as e:
            return {"role": stage["role"], "stage": stage["name"], "summary": str(e),
                    "verdict": "NO-GO", "passed": False, "tests_passed": False,
                    "findings": [str(e)], "decisions": [], "challenges": [],
                    "artifacts": [], "adapter_error": True,
                    "usage": {"input_tokens": 0, "output_tokens": 0, "model": "error"}}

    def _trimmed_context(self) -> dict[str, Any]:
        """Curated stage context (ADR-008 budget, ADR-011 curation): the most
        recent stage's output travels verbatim minus the paper-trail fields
        (decisions and challenges are already recorded in decisions.md /
        challenges.md; usage is metering, not context); older stages travel
        as summary entries within the mission's context_budget characters.
        Every string is clamped and every list capped BEFORE serialization,
        so the budget is real content, not whitespace or one runaway field.
        """
        outputs = self.outputs
        if not outputs:
            return {}
        names = list(outputs)
        recent = names[-1]
        trimmed: dict[str, Any] = {}
        used = 0
        for name in names[:-1]:
            out = outputs[name] or {}
            summary = str(out.get("summary", ""))[:500]
            entry = {"summary": summary,
                     "verdict": out.get("verdict", "")}
            cost = len(json.dumps(entry, separators=(",", ":")))
            if used + cost > self.context_budget:
                break  # budget exhausted: older stages drop out first
            trimmed[name] = entry
            used += cost
        rec = dict(outputs[recent] or {})
        rec.pop("decisions", None)
        rec.pop("challenges", None)
        rec.pop("usage", None)
        trimmed[recent] = self._clamp_output(rec)
        return trimmed

    @staticmethod
    def _clamp_output(out: dict[str, Any]) -> dict[str, Any]:
        """Clamp long strings and cap lists (ADR-011). Applied only to the
        verbatim recent entry; the model needs its substance, not an unbounded
        echo of a chatty prior stage.
        """
        clamped: dict[str, Any] = {}
        for key, value in out.items():
            if isinstance(value, str):
                clamped[key] = value[:CONTEXT_STRING_CLAMP]
            elif isinstance(value, list):
                items = value[:CONTEXT_LIST_ITEMS]
                clamped[key] = [v[:CONTEXT_STRING_CLAMP] if isinstance(v, str)
                                else v for v in items]
            elif isinstance(value, dict):
                clamped[key] = {k: v[:CONTEXT_STRING_CLAMP]
                                 if isinstance(v, str) else v
                                 for k, v in value.items()}
            else:
                clamped[key] = value
        return clamped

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
