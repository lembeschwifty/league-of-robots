"""Diff-gated export of League role skills to portable prompt packs.

Cross-platform Phase 3 (ADR-013): the Vibe skills under
``skills/league-*/SKILL.md`` stay canonical; this module exports them as
provider-agnostic ``prompts/<role>.md`` packs usable with any backend
(frontier APIs, local models, aggregators).

Standing rules honored here:

- *de-personalization*: the mission owner's personal name must never appear
  in exported packs. The forbidden pattern is runtime configuration only
  (GitHub repo variable / env ``OWNER_NAME``, or ``--pattern``), never
  embedded in this code. Unconfigured means a visible SKIP, not a silent
  pass (same contract as ``tools/check_shipping_rules.py``).
- *diff-gated*: ``--write`` only touches files whose content changes and
  removes packs whose skill disappeared; the default ``--check`` reports
  drift without writing and exits 1 on drift, so CI can enforce pack
  freshness.
- stdlib only; no network.

Usage:

    python -m league_harness.cli export-prompts --skills-dir ../skills --out prompts          # check
    python -m league_harness.cli export-prompts --skills-dir ../skills --out prompts --write  # export
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# ---------------------------------------------------------------------------
# Frontmatter handling
# ---------------------------------------------------------------------------

_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_FM_KEY = re.compile(r"^(\w+):\s*\|?\s*$")
_FM_VALUE = re.compile(r"^\s{2,}(.*)$")


def _parse_frontmatter(block: str) -> dict:
    """Parse the pipe-block style used by the Vibe skill files."""
    meta: dict[str, str] = {}
    key = None
    for line in block.splitlines():
        m = _FM_KEY.match(line)
        if m:
            key = m.group(1)
            meta.setdefault(key, "")
            continue
        v = _FM_VALUE.match(line)
        if key is not None and v:
            meta[key] = (meta[key] + " " + v.group(1)).strip()
    return meta


def normalize_frontmatter(text: str) -> str:
    """Re-emit pipe-block frontmatter as clean single-line keys."""
    m = _FRONTMATTER.match(text)
    if not m:
        return text
    meta = _parse_frontmatter(m.group(1))
    name = meta.get("name", "").strip()
    desc = re.sub(r"\s+", " ", meta.get("description", "").strip())
    lines = ["---", f"name: {name}"]
    if desc:
        lines.append(f"description: {desc}")
    lines.append("---")
    return "\n".join(lines) + "\n" + text[m.end():]


# ---------------------------------------------------------------------------
# Wrapper stripping
# ---------------------------------------------------------------------------

# Lines that only make sense inside the Vibe skill runtime; dropped from the
# portable pack.
_DROP_PATTERNS = (
    re.compile(r"^Base directory for this skill:.*$", re.M),
    re.compile(r"^Relative paths in this skill are relative to this base directory\..*$", re.M),
    re.compile(r"^This skill's root SKILL\.md file is already loaded in this block; do not read it again\..*$", re.M),
    re.compile(r"^Use read_file only for needed support files under this base directory\..*$", re.M),
    re.compile(r"^Note: support files are mounted lazily; inspect this base directory and read only what you need\..*$", re.M),
    re.compile(r"^<skill_files>.*?</skill_files>\s*$", re.M | re.S),
)

# ---------------------------------------------------------------------------
# De-personalization (runtime-config pattern only)
# ---------------------------------------------------------------------------

def de_personalize(text: str, pattern: str | None) -> tuple[str, bool]:
    """Replace the configured personal-name pattern with generic wording.

    Returns (text, checked). With no pattern configured the text is returned
    unchanged and checked=False, and the caller must surface a visible SKIP.
    """
    if not pattern:
        return text, False
    regex = re.compile(pattern, re.IGNORECASE)
    out = regex.sub("the mission owner", text)
    # The forbidden name is typically an initialism ("Name B."): its
    # abbreviation period is part of the name, not sentence punctuation.
    # When the substituted wording is followed by whitespace and a
    # lowercase word, that period is grammatically wrong ("the mission
    # owner. says") — drop it. A period followed by an uppercase word or
    # end-of-line stays (sentence punctuation).
    out = re.sub(r"the mission owner\.\s+(?=[a-z])",
                 "the mission owner ", out)
    return out, True


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

_HEADER_TEMPLATE = (
    "<!-- Exported from the canonical Vibe skill {source}. The Vibe skill "
    "stays canonical; regenerate this pack with: -->\n"
    "<!-- python -m league_harness.cli export-prompts --skills-dir <skills> "
    "--out prompts --write -->\n\n"
)


def role_name(skill_dir: str | Path) -> str:
    """league-supervisor-bender -> league-supervisor-bender (folder stem)."""
    return Path(skill_dir).name


def transform(skill_md: str, source: str, pattern: str | None) -> tuple[str, bool]:
    """Turn a Vibe SKILL.md into a portable role pack.

    Returns (pack_text, de_personalized_flag).
    """
    out = normalize_frontmatter(skill_md)
    for pat in _DROP_PATTERNS:
        out = pat.sub("", out)
    out, checked = de_personalize(out, pattern)
    out = re.sub(r"\n{3,}", "\n\n", out).strip() + "\n"
    return _HEADER_TEMPLATE.format(source=source) + out, checked


def discover_skills(skills_dir: str | Path) -> list[Path]:
    """All league-* skill folders carrying a SKILL.md, sorted for stability."""
    root = Path(skills_dir)
    if not root.is_dir():
        raise ValueError(f"skills dir not found: {skills_dir}")
    skills = [d / "SKILL.md" for d in sorted(root.iterdir())
              if d.is_dir() and d.name.startswith("league-")]
    missing = [str(p) for p in skills if not p.is_file()]
    if missing:
        raise ValueError("skill folders missing SKILL.md: %s" % ", ".join(missing))
    if not skills:
        raise ValueError(f"no league-* skills found under {skills_dir}")
    return skills


def export(skills_dir: str | Path, out_dir: str | Path,
           write: bool = False, pattern: str | None = None) -> dict:
    """Export every league skill; diff-gated writes.

    Returns a report dict:
      {"added": [...], "changed": [...], "unchanged": [...],
       "removed": [...], "de_personalized": bool}
    """
    skills = discover_skills(skills_dir)
    out = Path(out_dir)
    if write:
        out.mkdir(parents=True, exist_ok=True)
    report = {"added": [], "changed": [], "unchanged": [],
              "removed": [], "de_personalized": False}
    expected: set[str] = set()
    for skill_md in skills:
        name = role_name(skill_md.parent) + ".md"
        expected.add(name)
        pack, checked = transform(skill_md.read_text(encoding="utf-8"),
                                  source=skill_md.parent.name, pattern=pattern)
        report["de_personalized"] = report["de_personalized"] or checked
        target = out / name
        if not write and not target.exists():
            report["added"].append(name)
            continue
        if not target.exists():
            report["added"].append(name)
        elif target.read_text(encoding="utf-8") != pack:
            report["changed"].append(name)
        else:
            report["unchanged"].append(name)
            continue  # identical: do not touch (diff-gated)
        if write:
            target.write_text(pack, encoding="utf-8")
    if not out.is_dir():
        return report  # check-only against a missing dir: nothing exists yet
    for p in sorted(out.glob("*.md")):
        if p.name not in expected:
            report["removed"].append(p.name)
            if write:
                p.unlink()
    return report


def has_drift(report: dict) -> bool:
    return bool(report["added"] or report["changed"] or report["removed"])


def default_pattern() -> str | None:
    """Runtime-only de-personalization pattern (env OWNER_NAME)."""
    return os.environ.get("OWNER_NAME") or None
