"""What each step of a mission makes, sorted for the archive (ADR-021).

The harness sorts by the step that made the work, so nothing is left to a
model's judgment. This module only prepares; `discord.py` posts the result.
"""

import io
import os
import re
import zipfile
from typing import Any

from .gates import evaluate_gate
from .test_runner import read_files

# Category -> the steps whose work belongs in it, in the order of a project.
CATEGORIES = {
    "Design": ("architect",),
    "Prototype": ("prototype",),
    "Code": ("implementer",),
    "Tests": ("test",),
    "Reviews": ("review", "security", "qa", "uat"),
    "Release": ("release-prep",),
    "Debrief": ("debrief", "high-council"),
}
OTHER = "Other work"  # steps that a mission added itself
LOGS = ("decisions.md", "challenges.md")


# How the chat and the archive name the built-in steps; others go by their name.
STEP_LABELS = {
    "architect": "the design", "prototype": "the prototype",
    "implementer": "the build", "test": "the tests",
    "review": "the code review", "security": "the security review",
    "qa": "the quality check", "uat": "the user test",
    "release-prep": "the release plan", "debrief": "the debrief",
    "high-council": "the closing brief",
    "interface-signoff": "the interfaces",
    "prototype-review": "the prototype", "final-gate": "the release",
}


def label(stage: str) -> str:
    return STEP_LABELS.get(stage, stage)


def _document(stage: str, out: dict[str, Any]) -> str:
    """One step's work as a readable file."""
    lines = [f"# {stage}", ""]
    if out.get("verdict"):
        lines += [f"Verdict: {out['verdict']}", ""]
    lines += [str(out.get("summary") or ""), ""]
    findings = out.get("findings")
    if isinstance(findings, list) and findings:
        lines += ["## Findings", "", *(f"- {f}" for f in findings), ""]
    if out.get("deliverable"):
        lines += ["## Work", "", str(out["deliverable"]), ""]
    return "\n".join(lines)


def _zip(files: dict[str, str]) -> bytes:
    """The same files always give the same bytes, so that an unchanged build is
    not archived twice."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name, text in sorted(files.items()):
            z.writestr(zipfile.ZipInfo(name), text, zipfile.ZIP_DEFLATED)
    return data.getvalue()


def category(stage: str) -> str:
    return next((name for name, stages in CATEGORIES.items() if stage in stages),
                OTHER)


def step_files(stage: str, out: dict[str, Any]) -> dict[str, bytes]:
    """File name -> content for one step: what it said, and its code as a zip."""
    files = {f"{stage}.md": _document(stage, out).encode("utf-8")}
    code = read_files(out.get("deliverable"))
    if code:
        files[f"{stage}-files.zip"] = _zip(code)
    return files


def item(project: dict[str, Any], stage: str, title: str, out: dict[str, Any],
         passed: bool) -> dict[str, Any]:
    """One step's work, ready for the archive."""
    files = step_files(stage, out)
    # A zip hides its text, so the document, which has all of it, is searched.
    return {"event": "archive", "project": project["name"],
            "about": project["description"], "stage": stage, "title": title,
            "category": category(stage), "passed": passed, "files": files,
            "secret": find_secret(files[f"{stage}.md"].decode("utf-8"))}


def from_run(project: dict[str, Any], stages: list[dict[str, Any]],
             entries: list[dict[str, Any]], run_dir: str) -> list[dict[str, Any]]:
    """The items of a mission that already ran, from its saved steps."""
    known = {s["name"]: s for s in stages if s["role"] != "owner"}
    items = []
    for entry in entries:
        stage, out = known.get(entry.get("stage")), entry.get("output")
        if stage and isinstance(out, dict) and not entry.get("resumed"):
            passed = evaluate_gate(stage.get("gate"), out)[0]
            items.append(item(project, stage["name"], label(stage["name"]),
                              out, passed))
    return items + [logs(project, run_dir)]


def logs(project: dict[str, Any], run_dir: str) -> dict[str, Any]:
    """The mission's own records, once it is complete."""
    files = {}
    for name in LOGS:
        try:
            with open(os.path.join(run_dir, name), "rb") as f:
                files[name] = f.read()
        except OSError:
            pass
    text = b"\n".join(files.values()).decode("utf-8", "replace")
    return {"event": "archive", "project": project["name"],
            "about": project["description"], "stage": "records",
            "title": "decisions and challenges", "category": "Debrief",
            "passed": True, "files": files, "secret": find_secret(text)}


_SECRETS = {
    "a private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "a Discord webhook address": r"discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]{20,}",
    "a Discord bot token": r"\b[MNO][\w-]{23,27}\.[\w-]{6}\.[\w-]{27,}",
    "a GitHub token": r"\b(?:gh[pousr]_\w{30,}|github_pat_\w{30,})",
    "an API key": r"\b(?:sk-[\w-]{20,}|AKIA[0-9A-Z]{16}|AIza[\w-]{35}|xox[abprs]-[\w-]{10,})",
}
_SECRET_NAMES = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|WEBHOOK|BOT", re.I)


def find_secret(text: str) -> str:
    """What kind of secret the text seems to hold, or "". It knows the values in
    this computer's own variables and the common kinds of key, not every kind."""
    for name, value in os.environ.items():
        if len(value) >= 12 and _SECRET_NAMES.search(name) and value in text:
            return f"the value of {name}"
    return next((kind for kind, pattern in _SECRETS.items()
                 if re.search(pattern, text)), "")
