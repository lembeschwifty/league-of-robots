#!/usr/bin/env python3
"""Enforce League standing shipping rules (CI helper).

Standing rule 1 — changelog (adopted 2026-11-27): a change that is not
in the changelog is not properly shipped. If a push or PR changes code
paths (league_harness/, tests/, docs/, tools/, examples/, .github/),
then CHANGELOG.md must change in the same push and must carry an
"## [Unreleased]" section.

Standing rule 2 — de-personalization (commit 81742c9): before any
push to GitHub, every mention of the mission owner's personal name must
use the generic "mission owner" wording. The forbidden pattern is
supplied at runtime (GitHub repo variable OWNER_NAME, or --pattern) so
the name itself never lives in this repository.

Stdlib only; no network access.
"""

import argparse
import os
import re
import subprocess
import sys

CODE_PATHS = (
    "league_harness/",
    "tests/",
    "docs/",
    "tools/",
    "examples/",
    ".github/",
)

MAX_SCAN_BYTES = 1_000_000  # skip files larger than 1 MB
ZERO_SHA = "0" * 40


def run_git(args, cwd=None):
    """Run a git command, returning stdout lines. Raises SystemExit on failure."""
    proc = subprocess.run(
        ["git"] + args, cwd=cwd, capture_output=True, text=True
    )
    if proc.returncode != 0:
        sys.stderr.write("git %s failed: %s\n" % (" ".join(args), proc.stderr.strip()))
        sys.exit(1)
    return [line for line in proc.stdout.splitlines() if line.strip()]


def check_changelog(before, after):
    """Fail if code changed in before..after but CHANGELOG.md did not."""
    if before == ZERO_SHA or not re.fullmatch(r"[0-9a-f]{40}", before or ""):
        print("changelog: SKIPPED (no valid base commit; first push of a branch)")
        return
    changed = run_git(["diff", "--name-only", before, after])
    code_changes = [p for p in changed if p.startswith(CODE_PATHS)]
    if not code_changes:
        print("changelog: OK (no code-path changes)")
        return
    if "CHANGELOG.md" not in changed:
        sys.stderr.write(
            "changelog: FAIL — code changed but CHANGELOG.md was not updated "
            "in the same push. Standing rule: a change that is not in the "
            "changelog is not properly shipped.\nChanged code paths:\n  %s\n"
            % "\n  ".join(code_changes)
        )
        sys.exit(1)
    with open("CHANGELOG.md", "r", encoding="utf-8") as fh:
        body = fh.read()
    if "## [Unreleased]" not in body:
        sys.stderr.write(
            "changelog: FAIL — CHANGELOG.md changed but has no "
            "'## [Unreleased]' section for the new entry.\n"
        )
        sys.exit(1)
    print("changelog: OK (%d code-path change(s) covered by CHANGELOG.md)" % len(code_changes))


def iter_text_files():
    """Yield tracked files small enough to scan, skipping binary blobs."""
    for path in run_git(["ls-files"]):
        try:
            if os.path.getsize(path) > MAX_SCAN_BYTES:
                continue
            with open(path, "rb") as fh:
                if b"\x00" in fh.read(4096):
                    continue  # binary
        except OSError:
            continue
        yield path


def check_personalization(pattern):
    """Fail if the owner's personal name appears in any tracked file."""
    if not pattern:
        print(
            "personalization: SKIPPED (no pattern configured; set the GitHub "
            "repo variable OWNER_NAME or pass --pattern)"
        )
        return
    regex = re.compile(pattern, re.IGNORECASE)
    hits = []
    for path in iter_text_files():
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for lineno, line in enumerate(fh, 1):
                    if regex.search(line):
                        hits.append("%s:%d: %s" % (path, lineno, line.strip()))
        except OSError:
            continue
    if hits:
        sys.stderr.write(
            "personalization: FAIL — the mission owner's name must not appear "
            "in the repo; use the generic 'mission owner' wording (standing "
            "rule, commit 81742c9).\n%s\n" % "\n".join(hits)
        )
        sys.exit(1)
    print("personalization: OK (no matches for the configured pattern)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="check", required=True)

    p_ch = sub.add_parser("changelog", help="code changed => CHANGELOG.md changed")
    p_ch.add_argument("--before", required=True, help="base commit SHA")
    p_ch.add_argument("--after", required=True, help="head commit SHA")

    p_pr = sub.add_parser("personalization", help="no owner personal name in repo")
    p_pr.add_argument(
        "--pattern",
        default=os.environ.get("OWNER_NAME", ""),
        help="regex for the forbidden name (default: env OWNER_NAME)",
    )

    args = parser.parse_args(argv)
    if args.check == "changelog":
        check_changelog(args.before, args.after)
    else:
        check_personalization(args.pattern)


if __name__ == "__main__":
    main()
