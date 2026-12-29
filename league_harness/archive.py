"""What a finished mission leaves behind, sorted for the archive (ADR-021).

The harness sorts by the step that made the work, so nothing is left to a
model's judgment. This module only collects; `discord.py` posts the result.
"""

import io
import os
import zipfile
from typing import Any

from .test_runner import read_files

# Category -> the steps whose work belongs in it, in the order of a project.
CATEGORIES = {
    "Design": ("architect",),
    "Prototype": ("prototype",),
    "Build": ("implementer",),
    "Tests": ("test",),
    "Reviews": ("review", "security", "qa", "uat"),
    "Release": ("release-prep",),
    "Records": ("debrief", "high-council"),
}
OTHER = "Other work"  # steps that a mission added itself
LOGS = ("decisions.md", "challenges.md")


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


def collect(outputs: dict[str, dict[str, Any]], owner_stages: set[str],
            run_dir: str) -> dict[str, dict[str, bytes]]:
    """Category -> file name -> content, from the last version of each step."""
    home = {stage: name for name, stages in CATEGORIES.items() for stage in stages}
    sorted_files: dict[str, dict[str, bytes]] = {
        name: {} for name in (*CATEGORIES, OTHER)}
    for stage, out in outputs.items():
        if stage in owner_stages or not isinstance(out, dict):
            continue
        place = sorted_files[home.get(stage, OTHER)]
        place[f"{stage}.md"] = _document(stage, out).encode("utf-8")
        code = read_files(out.get("deliverable"))
        if code:
            place[f"{stage}-files.zip"] = _zip(code)
    for name in LOGS:
        try:
            with open(os.path.join(run_dir, name), "rb") as f:
                sorted_files["Records"][name] = f.read()
        except OSError:
            pass
    return {name: files for name, files in sorted_files.items() if files}
