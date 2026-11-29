"""Tests for tools/check_shipping_rules.py (CI shipping-rule enforcement).

Each test builds a throwaway git repository, makes controlled commits,
and runs the script as a subprocess the same way CI does.
Stdlib only.
"""

import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "tools",
    "check_shipping_rules.py",
)
ZERO_SHA = "0" * 40


class GitSandbox(unittest.TestCase):
    """Build a two-commit repo and run the changelog check inside it."""

    def setUp(self):
        self.repo = tempfile.TemporaryDirectory()
        self.root = self.repo.name
        self._git("init", "-q")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "user.name", "League Tests")
        self._write("league_harness/dummy.py", "X = 1\n")
        self._write("CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n")
        self._git("add", "-A")
        self._git("commit", "-q", "-m", "base")
        self.base = self._git("rev-parse", "HEAD")[0]

    def tearDown(self):
        self.repo.cleanup()

    # helpers -----------------------------------------------------------

    def _git(self, *args):
        proc = subprocess.run(
            ["git"] + list(args), cwd=self.root, capture_output=True, text=True
        )
        if proc.returncode != 0:
            raise AssertionError("git %s failed: %s" % (args, proc.stderr))
        return proc.stdout.strip().splitlines()

    def _write(self, relpath, content):
        path = os.path.join(self.root, relpath)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)

    def _commit(self, paths):
        self._git("add", "-A")
        if paths is not None:
            self._git("add", *paths)
        self._git("commit", "-q", "--allow-empty", "-m", "change")
        return self._git("rev-parse", "HEAD")[0]

    def run_changelog(self, before, after):
        return subprocess.run(
            [sys.executable, SCRIPT, "changelog", "--before", before, "--after", after],
            cwd=self.root,
            capture_output=True,
            text=True,
        )

    def run_personalization(self, pattern=None):
        args = [sys.executable, SCRIPT, "personalization"]
        if pattern is not None:
            args += ["--pattern", pattern]
        return subprocess.run(args, cwd=self.root, capture_output=True, text=True)


class ChangelogCheckTests(GitSandbox):
    def test_code_change_with_changelog_entry_passes(self):
        self._write("league_harness/dummy.py", "X = 2\n")
        self._write("CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n- changed dummy\n")
        head = self._commit(None)
        result = self.run_changelog(self.base, head)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_code_change_without_changelog_fails(self):
        self._write("league_harness/dummy.py", "X = 2\n")
        head = self._commit(["league_harness/dummy.py"])
        result = self.run_changelog(self.base, head)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not properly shipped", result.stderr)

    def test_changelog_change_without_unreleased_section_fails(self):
        self._write("league_harness/dummy.py", "X = 2\n")
        self._write("CHANGELOG.md", "# Changelog\n\n## [1.0.0] - 2026-01-01\n- old\n")
        head = self._commit(None)
        result = self.run_changelog(self.base, head)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unreleased", result.stderr)

    def test_docs_only_change_without_changelog_fails(self):
        self._write("docs/new.md", "notes\n")
        head = self._commit(["docs/new.md"])
        result = self.run_changelog(self.base, head)
        self.assertEqual(result.returncode, 1)

    def test_non_code_change_passes(self):
        self._write("README.md", "# readme only\n")
        head = self._commit(None)
        result = self.run_changelog(self.base, head)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_zero_base_sha_skips(self):
        self._write("league_harness/dummy.py", "X = 2\n")
        head = self._commit(["league_harness/dummy.py"])
        result = self.run_changelog(ZERO_SHA, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SKIPPED", result.stdout)


class PersonalizationCheckTests(GitSandbox):
    def test_forbidden_name_fails(self):
        self._write("league_harness/dummy.py", 'OWNER = "Zapp Brannigan"\n')
        self._commit(["league_harness/dummy.py"])
        result = self.run_personalization("Zapp\\s+Brannigan")
        self.assertEqual(result.returncode, 1)
        self.assertIn("mission owner", result.stderr)

    def test_clean_repo_passes(self):
        result = self.run_personalization("Zapp\\s+Brannigan")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_pattern_skips(self):
        env = os.environ.copy()
        env.pop("OWNER_NAME", None)
        result = subprocess.run(
            [sys.executable, SCRIPT, "personalization"],
            cwd=self.root,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("SKIPPED", result.stdout)

    def test_binary_file_is_skipped(self):
        self._write("docs/blob.bin", "text\x00with\x00nuls\n")
        self._commit(None)
        result = self.run_personalization("blob")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
