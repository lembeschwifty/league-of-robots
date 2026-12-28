"""Design panel: models from other providers review the design (ADR-020).

The stage's own robot writes a draft. Every reviewer model then reads that
draft on its own, without seeing the other reviews, and the robot answers
each finding and delivers the final version. One author keeps the design
coherent; reviewers from other model families catch what the author's own
family tends to miss.

When a reviewer's account has no credit left, one stand-in (Mistral unless the
mission names another) reviews in its place.

Reviewers also say what in the harness made the work harder (an unclear
brief, missing context). Those notes are collected for the mission owner.
"""

import json
from typing import Any

from .adapters import build_adapter
from .agents import BASE_STANDING_ORDERS, HARNESS_NOTE
from .model_ports import ADAPTER_REGISTRY, AdapterError

DEFAULT_STAGES = ("architect", "prototype")
REVIEWER_ROLE = "design-reviewer"
MAX_REVIEWERS = 6
DEFAULT_STAND_IN = {"adapter": "mistral"}

REVIEWER_PROMPT = f"""\
You are a visiting design reviewer for the League of Robots. Another member \
wrote the draft; you bring a second, independent view. Your value is in what \
the author did not see, so think the problem through yourself before you \
judge the draft.

{BASE_STANDING_ORDERS}
{HARNESS_NOTE}"""

REVIEW_TASK = """\
The entry "draft" in the previous stage outputs is a colleague's answer to \
this assignment:
<assignment>
{task}
</assignment>

Review the draft. Do not redo the assignment and do not rewrite the draft.
- Check it against the assignment: missing or misread requirements, wrong \
assumptions, cases that would fail, needless complexity, criteria nobody \
could test.
- Where you would have chosen differently, name the alternative and what it \
gains and costs.
- "findings": one entry per point, most important first. Say where it is, \
what goes wrong, and what you suggest. Leave out matters of taste. An empty \
list is a good answer when the draft is sound.
- "verdict": "NO-GO" only if building from this draft would fail the \
assignment.
- Add the key "harness_notes": a list of strings about the way of working, \
not the draft. What in the assignment, the instructions or the material you \
were given was unclear, missing or in the way? Use an empty list if nothing \
was."""

REVISION_TASK = """\
{task}

You already wrote the entry "draft" in the previous stage outputs. Reviewers \
running on other AI models each read it on their own. Their reviews:
{reviews}

Now deliver the final version.
- Judge every finding on its reasoning. Reviewers can be wrong, and several \
saying the same is a reason to look closer, not proof. Take what improves the \
work, decline the rest, and keep the result one coherent piece.
- Record each finding in "challenges": "challenger" is the reviewer's name, \
"question" the finding, "answer" your reasoning, "outcome" either "accepted" \
or "declined".
- Stay within what the mission owner asked for and has already approved. Flag \
anything that would need a new approval.
- "deliverable" is the complete final version, not a list of changes."""


def label(reviewer: dict[str, Any]) -> str:
    model = reviewer.get("model")
    return reviewer["adapter"] + (f" ({model})" if model else "")


def _check_reviewer(r: Any) -> None:
    if (not isinstance(r, dict) or set(r) - {"adapter", "model"}
            or r.get("adapter") not in ADAPTER_REGISTRY):
        raise ValueError(
            f"Invalid design reviewer {r!r}: use an 'adapter' from "
            f"{sorted(ADAPTER_REGISTRY)} and, optionally, a 'model'.")
    if "model" in r and (not isinstance(r["model"], str) or not r["model"].strip()):
        raise ValueError(f"Design reviewer {r!r}: 'model' must be a "
                         "non-empty string or omitted.")


def validate(panel: Any, stages: list[dict[str, Any]]) -> None:
    """Fail before the run starts, not at the first design step."""
    if panel is None:
        return
    if not isinstance(panel, dict) or set(panel) - {
            "reviewers", "stages", "stand_in"}:
        raise ValueError(
            "'design_panel' must be an object with 'reviewers' and, "
            "optionally, 'stages' and 'stand_in'.")
    reviewers = panel.get("reviewers")
    if not isinstance(reviewers, list) or not 1 <= len(reviewers) <= MAX_REVIEWERS:
        raise ValueError(
            f"'design_panel' needs 1 to {MAX_REVIEWERS} 'reviewers', for "
            'example [{"adapter": "openai"}, {"adapter": "mistral"}].')
    for r in reviewers:
        _check_reviewer(r)
    if panel.get("stand_in", False) is not False:
        _check_reviewer(panel["stand_in"])
    labels = [label(r) for r in reviewers]
    if len(labels) != len(set(labels)):
        raise ValueError(f"The same design reviewer is listed twice: {labels}")
    if "stages" in panel:
        chosen = panel["stages"]
        if not isinstance(chosen, list) or not chosen:
            raise ValueError("'design_panel' 'stages' must be a non-empty "
                             "list of stage names or omitted.")
        # Verdict and sign-off steps judge work; there is no draft to review.
        fit = {s["name"] for s in stages
               if (s.get("gate") or {}).get("type") in (None, "always")
               and s["role"] != "owner"}
        bad = [name for name in chosen if name not in fit]
        if bad:
            raise ValueError(
                f"'design_panel' cannot review stages {bad}. Stages in this "
                f"mission that it can review: {sorted(fit)}.")
    elif not panel_stages(panel, stages):
        raise ValueError(
            f"'design_panel' has nothing to review: this mission has none of "
            f"the stages {list(DEFAULT_STAGES)}. Name others in its 'stages'.")


def panel_stages(panel: dict[str, Any], stages: list[dict[str, Any]]) -> set[str]:
    names = {s["name"] for s in stages}
    return names & set(panel.get("stages") or DEFAULT_STAGES)


def build_reviewers(panel: dict[str, Any], offline: bool) -> list[dict[str, Any]]:
    """One adapter per reviewer. A missing key stops the run here, before
    anything is paid for. An offline demo keeps the reviewers offline too."""
    built = []
    for r in panel["reviewers"]:
        config = {"adapter": "mock"} if offline else dict(r)
        built.append({"label": label(r), "model": r.get("model"),
                      "adapter": build_adapter(config)})
    return built


def build_stand_in(panel: dict[str, Any], offline: bool) -> dict[str, Any] | None:
    """Who reviews when another reviewer's account has no credit left. None
    when that provider already reviews: asking it twice adds nothing."""
    chosen = panel.get("stand_in", DEFAULT_STAND_IN)
    if (offline or chosen is False
            or chosen["adapter"] in {r["adapter"] for r in panel["reviewers"]}):
        return None
    try:
        adapter = build_adapter(dict(chosen))
    except AdapterError:
        if "stand_in" in panel:
            raise
        return None  # nobody asked for the default, so its key is optional
    return {"label": label(chosen), "model": chosen.get("model"),
            "adapter": adapter}


def entries(output: dict[str, Any], key: str) -> list[str]:
    """A list field as clean strings; models sometimes send one string or
    objects instead."""
    value = output.get(key) or []
    items = value if isinstance(value, list) else [value]
    return [i if isinstance(i, str) else json.dumps(i, ensure_ascii=False)
            for i in items if i]


def answered(output: dict[str, Any]) -> bool:
    return not output.get("adapter_error") and "parse_error" not in output


def problem(output: dict[str, Any]) -> str:
    """Why a reviewer is missing, in a few words; "" when it answered."""
    if answered(output):
        return ""
    if output.get("out_of_credit"):
        return "out of credit"
    if output.get("adapter_error"):
        reason = " ".join(output["summary"].split())
        return "no answer, " + (reason[:150] + "..." if len(reason) > 150 else reason)
    return "no usable answer"


def revision_task(task: str, reviews: list[tuple[str, dict[str, Any]]]) -> str:
    text = json.dumps(
        [{"reviewer": name, "verdict": out.get("verdict", ""),
          "summary": out.get("summary", ""), "findings": entries(out, "findings")}
         for name, out in reviews], ensure_ascii=False, indent=1)
    return REVISION_TASK.format(task=task, reviews=text)


def summary_line(review: dict[str, Any]) -> str:
    """What the mission owner reads at the next sign-off."""
    parts = []
    for r in review["reviewers"]:
        if not r["answered"]:
            parts.append(f"{r['reviewer']}: {r['problem']}")
        else:
            n = r["findings"]
            parts.append(f"{r['reviewer']}: {n} finding{'' if n == 1 else 's'}")
    return f"Reviewed by other models ({'; '.join(parts)}). {review['result']}"
