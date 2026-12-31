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

ADR-016 repairs the handoffs: each role receives the work it depends on in
full, and a failed gate replays every step between the fix and the check.

ADR-020 adds the design panel: models from other providers review a design
before the robot that wrote it delivers the final version.
ADR-022 adds the team chat: robots can ask each other between steps.

ADR-024 adds research stages: conclusions need exact quotes from the sources.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import backups, design_panel, research
from .adapters import AdapterError, build_adapter
from . import archive
from .archive import label as _label
from .agents import (ROLES, prompt_record, system_prompt, validate_customization,
                      PROMPT_MODES, VALID_ROLES, known_roles)
from .chat import (ARCHIVE, DEFAULT_FORUMS, DEFAULT_REPLIES, GENERAL, MAX_REPLIES,
                   OWNER_POST_LIMIT, PURPOSE_LIMIT, TeamChat)
from .discord import post_id
from .gates import evaluate_gate, GateError, validate_gates
from .model_ports import OutOfCredit
from .state import MissionState
from .test_runner import (FILE_FORMAT, TESTER_NOTE, find_runner,
                          read_files)

DEFAULT_CONTEXT_BUDGET = 4000

# Context curation clamps (ADR-011): the context the model receives is
# bounded field-by-field, never by slicing serialized JSON mid-string.
CONTEXT_STRING_CLAMP = 4000     # max chars for any single string field
CONTEXT_LIST_ITEMS = 25         # max list items carried in context
# The work product gets more room than other fields: up to three travel in
# one prompt, which still fits the default negotiated budget (240000 chars).
CONTEXT_DELIVERABLE_CLAMP = 60000

# Handoffs (ADR-016): whose latest output a role must see in full, besides
# the most recent stage and its own previous attempt. Roles not listed here
# (custom ones included) get DEFAULT_HANDOFF.
DEFAULT_HANDOFF = ("architect", "implementer")
HANDOFFS = {
    "architect": (),
    "implementer": ("architect",),
    # QA checks the tests as well as the build, so it needs the test code.
    "qa": ("architect", "implementer", "tester"),
    # Release planning must see which findings and conditions are still open.
    "devops": ("implementer", "tester", "security", "qa"),
    "council": ("architect",),
    "supervisor": (),
    "owner": (),
}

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

COUNCIL_TASK = (
    "Convene as the closing step of this mission. From how it went (the "
    "debrief, the design and the models used below), issue a Council Brief "
    "for the owner's next mission: (1) which model to keep or change per "
    "role, and why, (2) packages or tools worth considering, each flagged "
    "for security inspection first, (3) alternatives considered, and (4) a "
    "confidence label per recommendation. Label current model versions and "
    "prices Unconfirmed unless you could check them. Proposals only."
)

DEFAULT_PIPELINE = [
    {"name": "architect",  "role": "architect",  "gate": None},
    {"name": "interface-signoff", "role": "owner", "task": INTERFACE_SIGNOFF_TASK,
     "gate": {"type": "human", "prompt": INTERFACE_SIGNOFF_PROMPT}},
    {"name": "prototype", "role": "implementer",
     "task": PROTOTYPE_TASK, "gate": None, "replay": False},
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
    {"name": "high-council", "role": "council",
     "task": COUNCIL_TASK, "gate": {"type": "always"}},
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
     "task": PROTOTYPE_TASK, "gate": None, "replay": False},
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
    {"name": "high-council", "role": "council",
     "task": COUNCIL_TASK, "gate": {"type": "always"}},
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
    goal = mission.get("goal")
    if goal is not None and (not isinstance(goal, str) or not goal.strip()):
        raise ValueError("'goal' must be a non-empty string or omitted.")
    _validate_prompt_mode(mission)
    _validate_run_tests(mission)
    _validate_chat(mission)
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
    design_panel.validate(mission.get("design_panel"), stages)
    backups.validate(mission)


def _validate_prompt_mode(mission: dict[str, Any]) -> None:
    if mission.get("prompts", "full") not in PROMPT_MODES:
        raise ValueError(
            f"Invalid 'prompts' {mission['prompts']!r}: use one of "
            f"{sorted(PROMPT_MODES)}.")


def _validate_run_tests(mission: dict[str, Any]) -> None:
    if not isinstance(mission.get("run_tests", False), bool):
        raise ValueError("'run_tests' must be true or false.")


def _validate_chat(mission: dict[str, Any]) -> None:
    if not isinstance(mission.get("chat", False), bool):
        raise ValueError("'chat' must be true or false.")
    replies = mission.get("chat_replies", DEFAULT_REPLIES)
    if (not isinstance(replies, int) or isinstance(replies, bool)
            or not 0 <= replies <= MAX_REPLIES):
        raise ValueError(
            f"'chat_replies' must be a whole number from 0 to {MAX_REPLIES}: "
            "the most answers robots may give each other after one step.")
    if not isinstance(mission.get("chat_model", ""), str):
        raise ValueError("'chat_model' must be the name of a model.")
    _validate_forums(mission)


def _validate_forums(mission: dict[str, Any]) -> None:
    forums = mission.get("chat_forums", DEFAULT_FORUMS)
    if not isinstance(forums, dict):
        raise ValueError("'chat_forums' must map each forum's name to its "
                         "\"purpose\" and, if you like, your \"post\" there.")
    for name, forum in forums.items():
        where = f"'chat_forums' entry '{name}'"
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", name) or name in (
                GENERAL, ARCHIVE):
            raise ValueError(f"{where}: a name is 1 to 32 lowercase letters, "
                             "digits and hyphens, and not 'general' (the main "
                             "channel) or 'artifacts' (the archive).")
        if not isinstance(forum, dict) or set(forum) - {"purpose", "post"}:
            raise ValueError(f"{where} must be an object with \"purpose\" and, "
                             "if you like, \"post\".")
        purpose = forum.get("purpose")
        if (not isinstance(purpose, str) or not purpose.strip()
                or len(purpose) > PURPOSE_LIMIT):
            raise ValueError(f"{where} needs a \"purpose\" of at most "
                             f"{PURPOSE_LIMIT} characters: what belongs there.")
        post = forum.get("post")
        if post is None:
            continue
        if (not isinstance(post, dict) or set(post) - {"text", "link"}
                or not isinstance(post.get("text"), str)
                or not 0 < len(post["text"].strip()) <= OWNER_POST_LIMIT):
            raise ValueError(f"{where}: \"post\" must have the \"text\" of your "
                             f"post, at most {OWNER_POST_LIMIT} characters, and, "
                             "for Discord, its \"link\".")
        if "link" in post and not post_id(post["link"]):
            raise ValueError(f"{where}: the \"link\" is not a Discord post "
                             "link. In Discord, right-click the post and choose "
                             "Copy Link.")
    if mission.get("chat_forum") is not None and (
            not isinstance(mission["chat_forum"], str)
            or mission["chat_forum"] not in forums):
        raise ValueError("'chat_forum' must name one of the forums in "
                         "'chat_forums'. Without it, all talk stays in the "
                         "main channel.")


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
                 resume: bool = False,
                 chat_listener: Callable[[dict[str, Any]], None] | None = None,
                 archiver: Callable[[dict[str, Any]], None] | None = None):
        self.mission = mission
        self.stages = resolve_stages(mission)
        # Validation runs here too (not only in load_mission) so a pipeline
        # constructed directly from a dict gets the same fail-fast checks
        # (found by testing parallel-group validation, ADR-011).
        _validate_parallel_groups(self.stages)
        validate_gates(self.stages)
        validate_customization(mission.get("roles"), mission.get("extra_orders"))
        _validate_stage_roles(mission)
        _validate_prompt_mode(mission)
        _validate_run_tests(mission)
        panel = mission.get("design_panel")
        design_panel.validate(panel, self.stages)
        backups.validate(mission)
        _validate_chat(mission)
        for stage in self.stages:
            if "research_sources" in stage:
                research.validate_sources(stage["research_sources"])
        self.adapter = build_adapter(mission)
        # Who takes over when an account runs out of credit (ADR-021).
        self.backups = backups.build(mission, self.adapter.name)
        # Design panel (ADR-020): models from other providers review a draft.
        self.reviewers = (design_panel.build_reviewers(
            panel, offline=self.adapter.name == "mock") if panel else [])
        self._panel_stages = (design_panel.panel_stages(panel, self.stages)
                              if panel else set())
        # Real test runs (ADR-018). A mock mission delivers no code to run.
        self.test_runner = None
        if mission.get("run_tests") and self.adapter.name != "mock":
            self.test_runner = find_runner()
        self.max_iterations = int(mission.get("max_iterations", 3))
        self.context_budget = int(mission.get("context_budget", DEFAULT_CONTEXT_BUDGET))
        self.state = MissionState(mission["name"], run_dir)
        self.human_gate = human_gate_handler
        self.outputs: dict[str, Any] = {}
        self._adapter_calls = 0
        self._stage_roles = {s["name"]: s["role"] for s in self.stages}
        self._runs: dict[str, int] = {}      # times each stage ran
        self._failures: dict[str, int] = {}  # times each gate failed
        self._resumed: set[str] = set()
        self.archiver = archiver  # receives each step's work after its gate
        self.chat: TeamChat | None = None
        self._chat_usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        if mission.get("chat"):
            self.chat = TeamChat(run_dir, self._chat_members(), chat_listener,
                                 resume,
                                 mission.get("chat_forums", DEFAULT_FORUMS),
                                 mission.get("chat_forum") or "", self._chat_ask)
        if resume:
            self._seed_from_previous_run()

    @staticmethod
    def _unfinished(stage: dict[str, Any], out: dict[str, Any]) -> bool:
        """A failed call or unresolved research is never finished work, also
        when the stage has no gate that would say so."""
        return bool(out.get("adapter_error")) or (
            "research_sources" in stage
            and out.get("research_status") != "supported")

    def _seed_from_previous_run(self) -> None:
        """Resume support (ADR-008): reuse stages that already passed their
        gate in a prior run in the same run dir, so a blocked or interrupted
        mission replays only from the first unfinished stage. Human gates
        are never reused: sign-off is always re-asked.
        """
        previous = self.state.load_previous_stages()
        last_seq = -1
        for stage in self.stages:
            gate = stage.get("gate")
            if gate and gate.get("type") == "human":
                break  # sign-off is always fresh; everything after re-runs
            entries = previous.get(stage["name"], [])
            if not entries:
                break  # first unfinished stage: stop replaying
            # Only the latest attempt counts, and only if it ran after the
            # latest attempt of the stage before it: an older pass judged
            # work that has been replaced since (ADR-016).
            entry = entries[-1]
            try:
                passed, _ = evaluate_gate(gate, entry["output"])
            except GateError:
                passed = False
            if (not passed or entry["seq"] < last_seq
                    or self._unfinished(stage, entry["output"])):
                break
            last_seq = entry["seq"]
            self.outputs[stage["name"]] = entry["output"]
            self._resumed.add(stage["name"])
            self.state.record_stage({
                "stage": stage["name"], "role": stage["role"],
                "attempt": 0, "output": entry["output"], "resumed": True,
            })
            # Its draft and reviews were paid for too, so they stay counted.
            for name, steps in previous.items():
                if name.startswith(f"{stage['name']}/"):
                    self.state.record_stage({
                        **{k: v for k, v in steps[-1].items() if k != "seq"},
                        "attempt": 0, "resumed": True})

    def run(self) -> dict[str, Any]:
        """Run the mission to completion, a blocking sign-off, or a bounce limit."""
        try:
            result = self._run()
        except BaseException:
            self._tell("stopped", "The mission stopped before it was finished.")
            raise
        if result["status"] == "blocked":
            self._tell("blocked", f"Mission paused at {_label(result['stage'])}: "
                                  f"{result['reason'][:600]}", result["stage"])
        else:
            self._tell("complete", "Mission complete.")
        return result

    def _archive(self, group: list[dict[str, Any]], passed: bool) -> None:
        """Hand the work of a finished step to the archive (ADR-022)."""
        if not self.archiver:
            return
        for s in group:
            out = self.outputs.get(s["name"]) or {}
            if s["role"] != "owner" and not out.get("adapter_error"):
                self.archiver(archive.item(self.mission, s["name"],
                                           _label(s["name"]), out, passed))

    def _run(self) -> dict[str, Any]:
        # Capability negotiation (ADR-012): the negotiated record is the
        # first entry in the paper trail so a run's degraded stages can be
        # explained by what the backend actually declared. Resume ignores
        # it (no "output" key), so re-running a resumed mission just
        # re-negotiates and appends a fresh record.
        if self.test_runner:
            self.test_runner.check()
        caps = getattr(self.adapter, "capabilities", None)
        if caps:
            self.state.record_stage({"stage": "capabilities", "role": "orchestrator",
                                     "attempt": 0, "capabilities": caps})
        if self.chat:
            word = "Mission resumed" if self.chat.resumed else "New mission"
            self._tell("resume" if self.chat.resumed else "start",
                       f"{word}: {self.mission['name']}")
        index = {s["name"]: n for n, s in enumerate(self.stages)}
        i = 0
        target = replay_until = -1
        feedback: str | None = None
        while i < len(self.stages):
            group = self._collect_group(i)
            names = {s["name"] for s in group}
            if names <= self._resumed:
                self._resumed -= names  # reuse once; a replay runs it again
                i += len(group)
                continue
            if i < replay_until and i != target and self._skip_on_replay(group[0]):
                i += len(group)
                continue
            result = self._run_group(group, feedback if i == target else None)
            self._archive(group, result["status"] == "passed")
            if result["status"] == "blocked":
                self.state.finalize(f"blocked:{result['stage']}")
                return result
            if result["status"] == "bounced":
                # Go back to the fix, then forward again through every step
                # in between, so nothing is judged on outdated work.
                feedback = result["feedback"]
                self._tell("sent-back", f"Not passed yet: {_label(result['stage'])}. "
                                        f"Back to {_label(result['bounce_to'])} "
                                        "for a fix.", result["stage"])
                replay_until = max(replay_until, i)
                target = i = self._group_start(index[result["bounce_to"]])
                continue
            i += len(group)
        if self.archiver:
            self.archiver(archive.logs(self.mission, self.state.run_dir))
        self.state.finalize("complete")
        return {"status": "complete", "stage": None, "output": None}

    @staticmethod
    def _skip_on_replay(stage: dict[str, Any]) -> bool:
        """Sign-offs already given in this run stand during a replay, and a
        stage can opt out with "replay": false (the prototype does)."""
        gate = stage.get("gate") or {}
        return gate.get("type") == "human" or stage.get("replay") is False

    def _group_start(self, i: int) -> int:
        name = self.stages[i].get("parallel_group")
        while name and i > 0 and self.stages[i - 1].get("parallel_group") == name:
            i -= 1
        return i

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

    def _run_group(self, group: list[dict[str, Any]],
                   feedback: str | None) -> dict[str, Any]:
        """Run one stage, or a parallel group concurrently (ADR-011), record
        the outputs and judge the gates. Failures in a group are merged into
        one feedback for their shared bounce target.

        Returns status "passed", "bounced" (with bounce_to and feedback) or
        "blocked". A gate may fail max_iterations times per run in total, so
        nested replays cannot multiply the number of model calls.
        """
        for s in group:
            if s["role"] != "owner":
                self._tell("working", f"{self._member(s['role'])} is working on "
                                      f"{_label(s['name'])}", s["name"])
        if len(group) == 1:
            outs = [self._run_stage(group[0], feedback)]
        else:
            with ThreadPoolExecutor(max_workers=len(group)) as ex:
                outs = list(ex.map(lambda s: self._run_stage(s, feedback), group))
        for s, out in zip(group, outs):
            self._runs[s["name"]] = self._runs.get(s["name"], 0) + 1
            # Re-insert so the order of outputs is the order of the work.
            self.outputs.pop(s["name"], None)
            self.outputs[s["name"]] = out
            self.state.record_stage({
                "stage": s["name"], "role": s["role"],
                "attempt": self._runs[s["name"]],
                "prompt": prompt_record(s["role"], *self._prompt_args()),
                "output": out,
            })
            self._record_paper_trail(out)
        self._discuss(group, outs)

        for s, out in zip(group, outs):
            if self._unfinished(s, out) and "research_sources" in s:
                return {"status": "blocked", "stage": s["name"],
                        "reason": "Research unresolved. Review the evidence "
                                  "and the peer's feedback."}
        stage = group[0]
        gate = stage.get("gate") or {}
        if gate.get("type") == "human":
            question = f"[{stage['name']}] {gate.get('prompt', 'Approve?')}"
            if "{interfaces}" in question:
                # ADR-009: owner sign-off prompts can name the mission's
                # declared interfaces so the owner signs off on what they
                # see, not a generic question.
                declared = ", ".join(self.mission.get("interfaces", [])) or "none"
                question = question.replace("{interfaces}", declared)
            self._tell("sign-off", "Waiting for your sign-off in the terminal. "
                                   + question.split("] ", 1)[-1], stage["name"])
            if not self.human_gate(question, self._status_summary()):
                return {"status": "blocked", "stage": stage["name"],
                        "reason": "human gate: sign-off not given"}
            self._tell("signed-off", f"Signed off: {_label(stage['name'])}", stage["name"])
            return {"status": "passed", "stage": stage["name"], "output": outs[0]}

        failures = []
        for s, out in zip(group, outs):
            passed, reason = evaluate_gate(s.get("gate"), out)
            if not passed:
                failures.append((s, out, reason))
        if not failures:
            return {"status": "passed", "stage": group[-1]["name"],
                    "output": outs[-1]}
        failed = failures[0][0]["name"]
        reasons = "; ".join(f"{s['name']}: {reason}" for s, _, reason in failures)
        bounce_to = next((s["gate"]["bounce_to"] for s, _, _ in failures
                          if s["gate"].get("bounce_to")), None)
        if not bounce_to:
            return {"status": "blocked", "stage": failed,
                    "reason": f"gate failed: {reasons}"}
        for s, _, _ in failures:
            self._failures[s["name"]] = self._failures.get(s["name"], 0) + 1
            if self._failures[s["name"]] >= self.max_iterations:
                return {"status": "blocked", "stage": s["name"],
                        "reason": f"max_iterations ({self.max_iterations}) "
                                  f"reached at stage {s['name']!r}: {reasons}"}
        findings = [f for _, out, _ in failures for f in out.get("findings", [])]
        return {"status": "bounced", "stage": failed, "bounce_to": bounce_to,
                "feedback": f"Gate not passed yet at {reasons}. "
                            f"Findings: {findings}. Address each finding, and "
                            "stay within the interfaces and prototype the "
                            "mission owner approved; flag anything that would "
                            "need a new approval."}

    def _member(self, role: str) -> str:
        custom = (self.mission.get("roles") or {}).get(role, {})
        return custom.get("name") or ROLES.get(role, {}).get("name") or role

    def _chat_members(self) -> dict[str, str]:
        """Who can be asked: the robots with a step in this mission."""
        return {s["role"]: self._member(s["role"]) for s in self.stages
                if s["role"] != "owner"}

    def _tell(self, event: str, text: str, stage: str = "") -> None:
        if self.chat:
            self.chat.status(event, text, stage)

    def _discuss(self, group: list[dict[str, Any]],
                 outs: list[dict[str, Any]]) -> None:
        """Post what the robots say about their work, then let teammates
        answer (ADR-022). The verdicts are in by now and chat never changes
        them; what was said reaches every later step."""
        if not self.chat:
            return
        said = []
        for s, out in zip(group, outs):
            if s["role"] == "owner":
                continue
            if out.get("adapter_error"):
                self._tell("trouble", f"{self._member(s['role'])} could not "
                                      f"finish {_label(s['name'])}: the model did not "
                                      "answer.", s["name"])
                continue
            messages = (self.chat.read_messages(out.get("messages") or [])
                        or self.chat.read_messages(out.get("summary")))
            model = (out.get("usage") or {}).get("model", "")
            said += [self.chat.say(s["role"], m, s["name"], model)
                     for m in messages]
            if out.get("test_run"):
                self._tell("test-run", f"Real test run: "
                                       f"{out['test_run']['summary'][:600]}",
                           s["name"])
        if group[-1] is self.stages[-1]:
            return  # nobody is left to use an answer
        self.chat.discuss(said, self.mission.get("chat_replies", DEFAULT_REPLIES),
                          self._chat_turn)

    def _chat_turn(self, role: str, questions: list[dict[str, Any]]
                   ) -> tuple[list[dict[str, str]], str]:
        """Ask one robot to answer its teammates."""
        stage = questions[-1]["stage"]
        self._tell("replying", f"{self._member(role)} is replying", stage)
        own = [n for n in self.outputs if self._stage_roles.get(n) == role]
        outputs = {}
        for name, out in self.outputs.items():
            if self._stage_roles.get(name) == "owner":
                continue
            if name in own[-1:]:
                outputs[name] = self._for_context(
                    out, tested=role == "tester")
            elif name in {q["stage"] for q in questions}:
                outputs[name] = {
                    k: v for k, v in self._for_context(
                        out, tested=self._stage_roles.get(name) == "tester").items()
                    if k != "deliverable"}
            else:
                outputs[name] = {"summary": str(out.get("summary", ""))[:500],
                                 "verdict": out.get("verdict", "")}
        # A small context window loses the end of its own work, visibly, and
        # keeps the question.
        room = (getattr(self.adapter, "capabilities", None) or {}).get(
            "context_chars", CONTEXT_DELIVERABLE_CLAMP) // 2
        for out in outputs.values():
            text = out.get("deliverable") or ""
            if len(text) > room:
                out["deliverable"] = (text[:room] + f"\n[...{len(text) - room} "
                                      "more characters not shown...]")
        work = json.dumps(outputs, separators=(",", ":"), ensure_ascii=False)
        context = (f"Mission: {self.mission['name']}\n"
                   f"Mission brief: {self.mission['description']}\n\n"
                   "The work so far (your own latest step in full, the others "
                   f"in short):\n{work}")
        try:
            content, usage = self._chat_call(
                role, system_prompt(role, *self._prompt_args()),
                self.chat.turn_prompt(role, questions, context),
                f"chat after {stage}")
        except AdapterError:
            # A missing answer is not worth a mission: the question stays in
            # the transcript for the next steps.
            self._tell("trouble", f"{self._member(role)} could not reply: the "
                                  "model did not answer.", stage)
            return [], ""
        return self.chat.read_turn(content), str(usage.get("model") or "")

    def _chat_ask(self, system: str, prompt: str) -> str:
        """The check of one message before it enters a forum. "" when the
        model does not answer, which keeps the message out."""
        try:
            return self._chat_call("supervisor", system, prompt, "forum check")[0]
        except AdapterError:
            return ""

    def _chat_call(self, role: str, system: str, prompt: str,
                   record: str) -> tuple[str, dict[str, Any]]:
        content, usage = self.adapter.chat(
            role, system, prompt,
            self.mission.get("chat_model") or self.mission.get("model"))
        self._chat_usage["calls"] += 1
        for key in ("input_tokens", "output_tokens"):
            self._chat_usage[key] += int(usage.get(key) or 0)
        # Metered like a step, under a name that no mission step can have.
        self.state.record_stage({"stage": record, "role": role, "attempt": 1,
                                 "output": {"usage": usage}})
        return content, usage

    def _prompt_args(self) -> tuple[Any, Any, str]:
        return (self.mission.get("roles"), self.mission.get("extra_orders"),
                self.mission.get("prompts", "full"))

    def _task_text(self, stage: dict[str, Any]) -> str:
        """The mission brief travels with every step (ADR-016): a stage with
        its own task used to lose the description, and 'goal' was unread."""
        lines = [f"Mission brief: {self.mission['description']}"]
        if self.mission.get("goal"):
            lines.append(f"Goal: {self.mission['goal']}")
        if self.mission.get("interfaces"):
            lines.append(f"Target interfaces: {', '.join(self.mission['interfaces'])}")
        if stage["role"] in ("supervisor", "council"):
            # Usage is stripped from the context, but the closing steps
            # report on cost and models, so they get the metered figures.
            lines.append("Metered so far (stage: model, input/output tokens):")
            for name, out in self.outputs.items():
                use = (out or {}).get("usage") or {}
                review = (out or {}).get("design_review") or {}
                steps = [(f"{name}, {step['step']}", step["usage"])
                         for step in review.get("metered", [])]
                if use or not steps:
                    steps.append((name, use))
                for step_name, used in steps:
                    lines.append(f"- {step_name}: {used.get('model', 'unknown')}, "
                                 f"{used.get('input_tokens', 0)}/"
                                 f"{used.get('output_tokens', 0)}")
            notes = [n for out in self.outputs.values() for n in
                     ((out or {}).get("design_review") or {}).get("harness_notes", [])]
            if notes:
                lines.append("What the design reviewers said about our way of "
                             "working (weigh it, they saw one step only):")
                lines += [f"- {n}" for n in notes]
            if self._chat_usage["calls"]:
                lines.append(f"- team chat, {self._chat_usage['calls']} replies and checks: "
                             f"{self._chat_usage['input_tokens']}/"
                             f"{self._chat_usage['output_tokens']}")
        real = self._last_test_run()
        if real and stage["role"] not in ("implementer", "tester"):
            lines.append(f"Real test run, done by the harness: {real['summary']}")
        step = stage.get("task") or "Do your role's part of this mission."
        if self.test_runner and stage["role"] == "implementer" \
                and stage["name"] != "prototype":
            step += f"\n\n{FILE_FORMAT}"
        elif self.test_runner and stage["role"] == "tester":
            step += f"\n\n{FILE_FORMAT} {TESTER_NOTE}"
        if self.chat and stage["role"] != "owner":
            step += f"\n\n{self.chat.step_note(stage['role'])}"
        return "\n".join(lines) + f"\n\nYour step: {step}"

    def _run_stage(self, stage: dict[str, Any], feedback: str | None) -> dict[str, Any]:
        task = self._task_text(stage)
        if feedback:
            task = f"{task}\n\nPRIOR FEEDBACK TO ADDRESS:\n{feedback}"
        context = {"mission": self.mission["name"],
                   "outputs": self._trimmed_context(stage)}
        if "research_sources" in stage:
            return self._research(stage, task, context)
        out = self._ask_robot(stage, task, context)
        if out.get("adapter_error"):
            return out
        # Only the first version goes to the panel: a replay answers specific
        # findings, and reviewing it again would multiply the cost.
        if stage["name"] in self._panel_stages and not self._runs.get(stage["name"]):
            out = self._review_design(stage, task, context, out)
        if self.test_runner and stage["role"] == "tester":
            self._run_tests(out)
        return out

    def _research(self, stage: dict[str, Any], task: str,
                  context: dict[str, Any]) -> dict[str, Any]:
        """Propose, answer and, if needed, consult a peer (ADR-024)."""
        def call(role: str, instruction: str) -> dict[str, Any]:
            out = self._ask_robot({**stage, "role": role},
                                  f"{task}\n{instruction}", context)
            if out.get("adapter_error"):
                raise AdapterError(out["summary"])
            return out
        return research.investigate(stage, call)

    def _ask_robot(self, stage: dict[str, Any], task: str,
                   context: dict[str, Any]) -> dict[str, Any]:
        """The robot's own work, by the mission's adapter or, when that
        account has no credit left, by the first backup that answers."""
        def ask(adapter: Any, model: str | None) -> dict[str, Any]:
            return self._ask(adapter, stage["role"], system_prompt(
                stage["role"], *self._prompt_args()), task, context,
                stage["name"], model)

        # Per-stage model tiering (ADR-008); mission-level model is the
        # default, env var the fallback inside the adapter.
        out = ask(self.adapter, stage.get("model") or self.mission.get("model"))
        if not out.get("out_of_credit"):
            return out
        tried = []
        for backup in self.backups:
            if not backup["adapter"]:
                tried.append(f"{backup['label']}: not set up")
                continue
            other = ask(backup["adapter"], backup["model"])
            if not other.get("adapter_error"):
                return {**other, "stand_in": {
                    "by": backup["label"], "name": backup["name"],
                    "for": self.adapter.name}}
            tried.append(f"{backup['label']}: {design_panel.problem(other)}")
        reason = (f"{out['summary']} No backup could take over"
                  + (f" ({'; '.join(tried)})." if tried else "."))
        return {**out, "summary": reason, "findings": [reason]}

    def _ask(self, adapter: Any, role: str, system: str, task: str,
             context: dict[str, Any], stage: str,
             model: str | None) -> dict[str, Any]:
        """One model call. A failure becomes an output that no gate passes."""
        self._adapter_calls += 1
        try:
            return adapter.run_stage(role=role, system_prompt=system, task=task,
                                     context=context, stage=stage, model=model)
        except AdapterError as e:
            return {"role": role, "stage": stage, "summary": str(e),
                    "verdict": "NO-GO", "passed": False, "tests_passed": False,
                    "findings": [str(e)], "decisions": [], "challenges": [],
                    "artifacts": [], "adapter_error": True,
                    "out_of_credit": isinstance(e, OutOfCredit),
                    "usage": {"input_tokens": 0, "output_tokens": 0, "model": "error"}}

    def _review_design(self, stage: dict[str, Any], task: str,
                       context: dict[str, Any],
                       draft: dict[str, Any]) -> dict[str, Any]:
        """Draft, independent reviews by other models, final version (ADR-020).

        A reviewer that fails never blocks the mission; the owner sees at
        sign-off who did not answer and why. When an account has no credit
        left, the first backup that answers gives one review in its place.
        """
        name = stage["name"]
        self.state.record_stage({"stage": f"{name}/draft", "role": stage["role"],
                                 "attempt": 1, "output": draft})
        with_draft = {**context, "outputs": {
            **context["outputs"], "draft": self._for_context(draft)}}
        review_task = design_panel.REVIEW_TASK.format(task=task)

        def review(reviewer: dict[str, Any]) -> dict[str, Any]:
            step = f"{name}/review by {reviewer['label']}"
            out = self._ask(reviewer["adapter"], design_panel.REVIEWER_ROLE,
                            design_panel.REVIEWER_PROMPT, review_task,
                            with_draft, step, reviewer["model"])
            # Recorded as it arrives, so a watcher sees each review live.
            self.state.record_stage({"stage": step, "attempt": 1, "output": out,
                                     "role": design_panel.REVIEWER_ROLE,
                                     "reviewer": reviewer["label"]})
            return out

        with ThreadPoolExecutor(max_workers=len(self.reviewers)) as ex:
            outs = list(ex.map(review, self.reviewers))
        reviews = [(r["label"], out) for r, out in zip(self.reviewers, outs)]
        unpaid = [who for who, out in reviews if out.get("out_of_credit")]
        on_panel = {r["name"]: False for r in self.reviewers}
        for r, out in zip(self.reviewers, outs):
            on_panel[r["name"]] |= design_panel.answered(out)
        author = (draft.get("stand_in") or {}).get("name", self.adapter.name)
        for backup in self.backups if unpaid else []:
            if on_panel.get(backup["name"]):
                break  # it already reviews, and asking it twice adds nothing
            if (backup["name"] in on_panel or backup["name"] == author
                    or not backup["adapter"]):
                continue
            who = f"{backup['label']}, for {' and '.join(unpaid)}"
            out = review({**backup, "label": who})
            reviews.append((who, out))
            if design_panel.answered(out):
                break
        usable = [(who, out) for who, out in reviews if design_panel.answered(out)]
        notes = [f"{who}: {note}" for who, out in usable
                 for note in design_panel.entries(out, "harness_notes")]
        self.state.record_harness_notes(name, notes)
        metered = [{"step": "draft", "usage": draft.get("usage") or {}},
                   *({"step": f"review by {who}", "usage": out.get("usage") or {}}
                     for who, out in reviews)]

        final, revised = draft, None
        if not usable:
            result = "No review arrived, so this is the unreviewed draft."
        elif not any(design_panel.entries(out, "findings") for _, out in usable):
            result = "They found nothing to change."
        else:
            revised = self._ask_robot(
                stage, design_panel.revision_task(task, usable), with_draft)
            if design_panel.answered(revised) and (
                    revised.get("deliverable") or not draft.get("deliverable")):
                final = revised
                result = "The design was revised after their reviews."
            else:
                self.state.record_stage({"stage": f"{name}/failed revision",
                                         "role": stage["role"], "attempt": 1,
                                         "output": revised})
                metered.append({"step": "failed revision",
                                "usage": revised.get("usage") or {}})
                result = ("The revision failed, so this is the draft and their "
                          "findings are still open.")
                revised, final = None, {**draft, "findings": [
                    *design_panel.entries(draft, "findings"),
                    *(f"Open, from {who}: {f}" for who, out in usable
                      for f in design_panel.entries(out, "findings"))]}
        if final is not revised:
            # The draft's tokens are already recorded with the draft itself.
            final = {**final, "usage": {}}
        return {**final, "design_review": {
            "reviewers": [{"reviewer": who, "answered": design_panel.answered(out),
                           "problem": design_panel.problem(out),
                           "verdict": out.get("verdict", ""),
                           "findings": len(design_panel.entries(out, "findings"))}
                          for who, out in reviews],
            "result": result, "harness_notes": notes, "metered": metered}}

    def _last_test_run(self) -> dict[str, Any] | None:
        runs = [out["test_run"] for out in self.outputs.values()
                if (out or {}).get("test_run")]
        return runs[-1] if runs else None

    def _run_tests(self, out: dict[str, Any]) -> None:
        """Run the tester's and the builder's tests on the build (ADR-018).
        The real result replaces the tester's own prediction."""
        builds = [o for n, o in self.outputs.items()
                  if self._stage_roles.get(n) == "implementer"]
        build = read_files(builds[-1].get("deliverable")) if builds else {}
        tests = read_files(out.get("deliverable"))
        out["predicted_tests_passed"] = out.get("tests_passed")
        if build and tests:
            # The build wins, so a test file can never replace the code it tests.
            result = self.test_runner.run({**tests, **build})
            if result["ran"]:
                out["tests_passed"] = result["passed"]
            # Otherwise the sandbox failed, not the code. The prediction
            # stands, and the owner reads at sign-off that nothing was run.
        else:
            out["tests_passed"] = False
            who = "tester" if build else "builder"
            result = {"ran": False, "passed": False, "tests": 0, "output": "",
                      "summary": f"The {who} handed over no files in the "
                                 f"asked format. {FILE_FORMAT}"}
        out["test_run"] = result
        finding = f"Real test run: {result['summary']}"
        if not result["passed"] and result["output"]:
            finding += f"\n{result['output']}"
        out["findings"] = [finding, *(out.get("findings") or [])]

    def _full_outputs_for(self, stage: dict[str, Any] | None) -> set[str]:
        """Names of the outputs this stage must see in full (ADR-016)."""
        # An owner stage records a sign-off, not work, so it never takes the
        # "most recent" place from the work it signed off.
        work = [n for n in self.outputs if self._stage_roles.get(n) != "owner"]
        full = {(work or list(self.outputs))[-1]}
        if stage is None:
            return full
        role = stage["role"]
        for needed in (*HANDOFFS.get(role, DEFAULT_HANDOFF), role):
            latest = [n for n in work if self._stage_roles.get(n) == needed]
            full.update(latest[-1:])
        return full

    def _trimmed_context(self, stage: dict[str, Any] | None = None) -> dict[str, Any]:
        """Curated stage context (ADR-008 budget, ADR-011 curation, ADR-016
        handoffs): the outputs this role depends on travel in full, minus the
        paper-trail fields (decisions and challenges are already recorded in
        decisions.md / challenges.md; usage is metering, not context); other
        stages travel as summary entries within the mission's context_budget
        characters, newest first. Every string is clamped and every list
        capped BEFORE serialization, so the budget is real content, not
        whitespace or one runaway field.
        """
        if not self.outputs:
            return {}
        full = self._full_outputs_for(stage)
        picked: dict[str, Any] = {}
        used = 0
        budget_left = True
        for name in reversed(self.outputs):
            out = self.outputs[name] or {}
            if name in full:
                picked[name] = self._for_context(
                    out, tested=self._stage_roles.get(name) == "tester")
            elif budget_left:
                entry = {"summary": str(out.get("summary", ""))[:500],
                         "verdict": out.get("verdict", "")}
                used += len(json.dumps(entry, separators=(",", ":")))
                if used > self.context_budget:
                    budget_left = False  # older stages drop out first
                else:
                    picked[name] = entry
        return {name: picked[name] for name in self.outputs if name in picked}

    @classmethod
    def _for_context(cls, out: dict[str, Any],
                     tested: bool = False) -> dict[str, Any]:
        """An output as the next robot sees it, without the paper trail."""
        if not tested:
            # Other roles fill this in as true, which reads as a test result.
            out = {k: v for k, v in out.items() if k != "tests_passed"}
        return cls._clamp_output(
            {k: v for k, v in out.items()
             if k not in ("decisions", "challenges", "usage", "design_review",
                          "stand_in", "messages")})

    @staticmethod
    def _clamp_output(out: dict[str, Any]) -> dict[str, Any]:
        """Clamp long strings and cap lists (ADR-011). Applied only to the
        entries that travel in full; the model needs its substance, not an unbounded
        echo of a chatty prior stage.
        """
        clamped: dict[str, Any] = {}
        for key, value in out.items():
            if key == "deliverable":
                text = value if isinstance(value, str) else json.dumps(
                    value, ensure_ascii=False)
                extra = len(text) - CONTEXT_DELIVERABLE_CLAMP
                if extra > 0:
                    text = (text[:CONTEXT_DELIVERABLE_CLAMP]
                            + f"\n[...{extra} more characters not shown...]")
                if text:
                    clamped[key] = text
            elif isinstance(value, str):
                clamped[key] = value[:CONTEXT_STRING_CLAMP]
            elif isinstance(value, list):
                items = value[:CONTEXT_LIST_ITEMS]
                clamped[key] = [v[:CONTEXT_STRING_CLAMP] if isinstance(v, str)
                                else v for v in items]
                if len(value) > len(items):
                    clamped[key].append(
                        f"[...{len(value) - len(items)} more not shown...]")
            elif isinstance(value, dict):
                clamped[key] = {k: v[:CONTEXT_STRING_CLAMP]
                                 if isinstance(v, str) else v
                                 for k, v in value.items()}
            else:
                clamped[key] = value
        return clamped

    @staticmethod
    def _entries(output: dict[str, Any], field: str, main: str) -> list[dict[str, Any]]:
        """The entries of a paper-trail field. Models sometimes send plain
        sentences instead of objects; those are kept under the main key."""
        value = output.get(field) or []
        items = value if isinstance(value, list) else [value]
        return [i if isinstance(i, dict) else {main: str(i)} for i in items]

    def _record_paper_trail(self, output: dict[str, Any]) -> None:
        for d in self._entries(output, "decisions", "decision"):
            self.state.record_decision(
                d.get("id", "?"), d.get("context", ""), d.get("options", ""),
                d.get("decision", ""), d.get("consequences", ""))
        for c in self._entries(output, "challenges", "question"):
            self.state.record_challenge(
                c.get("challenger", "?"), c.get("challenged", "?"),
                c.get("question", ""), c.get("answer", ""), c.get("outcome", ""))

    def _status_summary(self) -> str:
        lines = [f"Mission: {self.mission['name']}"]
        for name, out in self.outputs.items():
            lines.append(f"- {name}: {out.get('summary', '')}")
            if out.get("stand_in"):
                lines.append(f"  Done by {out['stand_in']['by']}, because "
                             f"{out['stand_in']['for']} is out of credit.")
            if out.get("test_run"):
                lines.append(f"  Real test run: {out['test_run']['summary']}")
            if out.get("design_review"):
                lines.append(f"  {design_panel.summary_line(out['design_review'])}")
        return "\n".join(lines)
