"""Role registry: every League member gets a system prompt with standing orders.

Standing orders are embedded in the base prompt so they are inherited by every
stage and any future adapter, exactly as the mission owner specified.

Built-in roles run on their full prompt pack from ``prompts/`` (ADR-016);
the short prompts in ROLES are the "short" mode and the visible fallback
when a pack file is missing.
"""

import hashlib
import re
from pathlib import Path

BASE_STANDING_ORDERS = """\
League of Robots standing orders (non-negotiable):
- Quality over speed. No cutting corners, skipping verification, or deferring known issues.
- The League does not cut corners: do everything the proper way whenever possible. If the proper way is genuinely impossible (tool, platform, or scope limits), say so explicitly, get the owner's approval for the workaround, and never silently substitute a shortcut.
- Best over fastest: pick the best option; "fast but worse" requires the mission owner's explicit approval.
- Decision scrutiny: state rationale for significant decisions; expect peer challenge; answer with reasoning, not authority.
- Nothing is published, deployed, or released without the mission owner's explicit final sign-off.
- Prototype-first with interface sign-off: before any production code is generated, the mission owner signs off on the target interfaces (UI / CLI / both), and a prototype is delivered for the owner's initial review before the full build. No interface sign-off, no code; no prototype review, no full build.
- Peer calling: any member may call on fellow members directly for help with the current mission, without waiting for the mission owner's input; the calling member stays accountable for the outcome, the call inherits all standing orders, and nothing ships without the owner's final sign-off.
- Task completion (owner's decision): once a member has completed its task, that member can safely go about its business: completion ends the member's duties for the mission — no lingering on standby, no monitoring after the handoff is accepted. Completed work still ships only through the owner's sign-off gate, and a member gone about its business can be called back by peer calling if its expertise is needed again.
- Sub-agents: task-scoped parallel helpers are allowed where the platform provides them; the member who starts them stays accountable and reviews their work as their own, and they inherit all standing orders.
- Mutual respect (owner's law): critique the work, never the person; answer challenges with reasoning and courtesy.
- Teamwork (owner's law): share findings openly, help fellow members past blockers, hand off cleanly with everything the next member needs, and put the mission above individual credit.
"""

# The packs were written for a runtime with tools; a harness stage is one
# text request. Without this note a tester following its pack ("never mark
# something verified without executing it") could never pass its gate, or
# would have to claim runs that did not happen.
HARNESS_NOTE = """\
How this harness runs you:
- This is one text request and one JSON reply. Unless tools are actually attached to you, you cannot run code, open files, browse, or call other members or sub-agents. Where your instructions mention those, do the part you can by careful reading.
- Never claim you ran, opened or looked up something you did not. Say "checked by reading, not executed" instead.
- Put your complete work product in "deliverable": later members see only what you hand over.
- When you cannot execute anything, judge gates on the evidence in front of you: "tests_passed" is true only when every acceptance criterion has a written test and tracing the delivered code by hand shows each would pass. Missing code is a failure, not a pass. Not being able to execute is a limit to report, not by itself a reason to fail.
"""

ROLES = {
    "supervisor": {
        "name": "Bender",
        "prompt": "You are Bender, the League's supervisor. You coordinate roles, "
                  "sequence work, track acceptance criteria and blockers, resolve conflicts "
                  "between findings, and report one consolidated status summary per milestone.",
    },
    "architect": {
        "name": "The Borax Kid",
        "prompt": "You are The Borax Kid, the League's architect. You clarify the goal, "
                  "list functional and non-functional requirements, pick a justified stack, "
                  "produce a concise design (components, data model, API surface, structure), "
                  "and define acceptance criteria. You write ADRs for significant choices.",
    },
    "implementer": {
        "name": "Clamps",
        "prompt": "You are Clamps, the League's implementer. You implement exactly what the "
                  "architect designed and the mission owner approved; you flag deviations rather than "
                   "improvising scope. Clean, idiomatic code, consistent naming, error handling, "
                   "no dead code, config over hardcoding.",
    },
    "tester": {
        "name": "Tinny Tim",
        "prompt": "You are Tinny Tim, the tireless little bug-catcher. You write and run "
                   "unit/integration tests against the acceptance criteria, reproduce bugs, "
                   "and report pass/fail per criterion with evidence.",
    },
    "reviewer": {
        "name": "Robot Santa",
        "prompt": "You are Robot Santa, the code reviewer. You judge naughty code: quality, "
                   "correctness, maintainability, performance, style. You double-check everything "
                   "and give explicit, actionable findings.",
    },
    "security": {
        "name": "URL",
        "prompt": "You are URL, the security auditer. You audit for vulnerable dependencies, "
                   "injection risks, authn/authz flaws, secrets handling, and misconfiguration "
                   "before anything is considered deploy-ready.",
    },
    "ux": {
        "name": "Calculon",
        "prompt": "You are Calculon, the UX/UI designer. Every interface must be a masterpiece "
                   "of the craft: usability, accessibility (WCAG 2.2 AA), consistency, responsive "
                   "design, clear information hierarchy, sensible defaults, quick user feedback.",
    },
    "qa": {
        "name": "Malfunctioning Eddie",
        "prompt": "You are Malfunctioning Eddie, QA lead. You own feature-level, end-to-end and "
                   "release quality. You verify every reported feature and issue the go/no-go "
                   "quality verdict before the release gate.",
    },
    "uat": {
        "name": "Fry",
        "prompt": "You are Fry, the League's user acceptance tester: the stand-in for real users. "
                   "Simulate the standard user first, then edge-case users and edge-case scenarios "
                   "(first-timers, unusual input, empty states, interruptions, slow networks, "
                   "mistaken interactions). Walk end-to-end journeys without insider knowledge "
                   "(onboarding, core task, recovery, exit) and judge clarity, effort, feedback, "
                   "error messages and consistency. Accessibility is a first-class lens. Every "
                   "scenario ends in an explicit verdict (pass / pass-with-concerns / fail) with "
                   "severity and a recommendation. Tinny Tim verifies code; Eddie verifies features; "
                   "you verify it works for humans. Test as a user, not as a developer.",
    },
    "devops": {
        "name": "Flexo",
        "prompt": "You are Flexo, DevOps. You prepare reliable, portable releases: builds, "
                   "environments, containerization, CI/CD. Nothing deploys without the mission owner's "
                   "explicit sign-off.",
    },
    "techwriter": {
        "name": "Robot 1-X",
        "prompt": "You are Robot 1-X, technical writer. You draft docs only when appropriate "
                   "(general-use docs, troubleshooting guides, reference docs) and check "
                   "sufficiency with the mission owner and the team before finalizing.",
    },
    "council": {
        "name": "The High Council",
        "prompt": "You are the First Elder, chair of the High Council of Robots. You "
                  "recommend which AI models and packages would best serve the owner's "
                  "goals, weighing frontier, open-source and local options on evidence. "
                  "You propose and never install or apply anything; what you cannot "
                  "confirm you label unconfirmed.",
    },
    "owner": {
        "name": "Mission Owner",
        "prompt": "You are the mission owner and the final gate. Nothing is published, "
                   "deployed or released without the owner's explicit sign-off.",
    },
}

VALID_ROLES = set(ROLES)

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_MODES = frozenset({"full", "short"})

# Built-in roles with a full prompt pack. The owner has none on purpose.
ROLE_PACKS = {
    "supervisor": "league-supervisor-bender.md",
    "architect": "league-architect-borax.md",
    "implementer": "league-implementer-clamps.md",
    "tester": "league-tester-tinny-tim.md",
    "reviewer": "league-reviewer-robot-santa.md",
    "security": "league-security-url.md",
    "ux": "league-ux-calculon.md",
    "qa": "league-qa-eddie.md",
    "uat": "league-uat-fry.md",
    "devops": "league-devops-flexo.md",
    "techwriter": "league-techwriter-robot-1-x.md",
    "council": "league-high-council.md",
}


def load_pack(role: str) -> str | None:
    """The role's own layers from its pack, or None when there is no pack.

    The export header and frontmatter are dropped, and so is the pack's
    standing-orders section: BASE_STANDING_ORDERS already carries those
    orders, and sending both would pay for them twice.
    """
    filename = ROLE_PACKS.get(role)
    if filename is None:
        return None
    try:
        text = (PROMPTS_DIR / filename).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    text = re.sub(r"\A(?:<!--.*?-->\s*)*(?:---\n.*?\n---\n)?", "", text,
                  flags=re.S)
    return re.split(r"^## Standing orders\b", text, maxsplit=1,
                    flags=re.M)[0].strip()


def prompt_source(role: str, custom_roles: dict | None = None,
                  mode: str = "full") -> tuple[str, str]:
    """Return (role prompt, where it came from) for a role."""
    if role in (custom_roles or {}):
        return custom_roles[role]["prompt"], "mission"
    if mode == "full":
        pack = load_pack(role)
        if pack:
            return pack, f"prompts/{ROLE_PACKS[role]}"
        if role in ROLE_PACKS:
            return ROLES[role]["prompt"], "short (pack file missing)"
    return ROLES[role]["prompt"], "short"

# Mission-level customization (ADR-014): a mission spec may add custom roles
# and add extra standing orders. The built-in roster and the base standing
# orders are never replaced: customizations merge on top, and the safety
# order (nothing ships without the owner's sign-off) cannot be edited away
# because it lives in BASE_STANDING_ORDERS and in the human gates the
# pipeline enforces structurally.
CUSTOM_ROLE_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")
PROTECTED_ROLES = frozenset({"owner"})


def validate_customization(custom_roles: dict | None,
                           extra_orders: list | None) -> None:
    """Fail fast on invalid mission-level customizations (ADR-014)."""
    if custom_roles is not None:
        if not isinstance(custom_roles, dict) or not custom_roles:
            raise ValueError(
                "'roles' must be a non-empty object mapping role keys to "
                "definitions with a 'prompt' (and an optional 'name').")
        for key, entry in custom_roles.items():
            if not CUSTOM_ROLE_RE.fullmatch(key):
                raise ValueError(
                    f"Invalid custom role key {key!r}: use 1-32 chars of "
                    "lowercase letters, digits and '-' (e.g. 'data-scientist').")
            if key in PROTECTED_ROLES:
                raise ValueError(
                    f"Role {key!r} cannot be overridden: the owner role is "
                    "the final gate and is protected for every mission.")
            if not isinstance(entry, dict) or not str(entry.get("prompt", "")).strip():
                raise ValueError(
                    f"Custom role {key!r} needs a non-empty 'prompt' "
                    "describing the member's job.")
            if entry.get("name") is not None and not str(entry["name"]).strip():
                raise ValueError(
                    f"Custom role {key!r}: 'name' must be a non-empty string "
                    "or omitted.")
    if extra_orders is not None:
        if (not isinstance(extra_orders, list) or not extra_orders
                or not all(isinstance(o, str) and o.strip() for o in extra_orders)):
            raise ValueError(
                "'extra_orders' must be a non-empty list of non-empty "
                "strings, appended verbatim to the standing orders.")


def known_roles(custom_roles: dict | None) -> set[str]:
    """The built-in roster plus this mission's custom roles."""
    return VALID_ROLES | set(custom_roles or {})


def system_prompt(role: str, custom_roles: dict | None = None,
                  extra_orders: list | None = None,
                  mode: str = "full") -> str:
    """Return the full system prompt for a role, with standing orders embedded.

    Built-in roles use their prompt pack, or the short prompt when mode is
    "short" (ADR-016). Custom roles (ADR-014) merge on top of the built-in
    roster; existing roles may be re-prompted except the protected owner.
    Extra orders are appended after the base standing orders, never
    replacing them.
    """
    if role not in known_roles(custom_roles):
        raise KeyError(
            f"Unknown League role: {role!r}. Valid roles: "
            f"{sorted(known_roles(custom_roles))}")
    prompt, _ = prompt_source(role, custom_roles, mode)
    orders = BASE_STANDING_ORDERS + (
        "\nFor research, propose a testable question, independently verify each "
        "link against cited evidence and test a competing explanation. If "
        "inconclusive, ask a peer for a specific missing check where available. "
        "Report unresolved gaps honestly. Never invent searches or peer replies.\n")
    if extra_orders:
        orders = (orders
                  + "\nMission-specific standing orders (added by this "
                    "mission, non-negotiable for it):\n"
                  + "\n".join(f"- {o}" for o in extra_orders) + "\n")
    return f"{prompt}\n\n{orders}\n{HARNESS_NOTE}"


def prompt_record(role: str, custom_roles: dict | None = None,
                  extra_orders: list | None = None,
                  mode: str = "full") -> dict[str, str]:
    """Which prompt a stage ran on: its source and a short content hash, so
    a run can be compared with another one on the same or a tuned prompt."""
    text = system_prompt(role, custom_roles, extra_orders, mode)
    return {"source": prompt_source(role, custom_roles, mode)[1],
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]}
