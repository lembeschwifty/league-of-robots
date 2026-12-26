"""Real test runs (ADR-018): the harness runs the tests the robots wrote.

The code comes from a model, so it only ever runs in a throwaway container:
no network, no access to this computer's files, no privileges, and limits on
memory, processes and time. Without Docker or Podman nothing is run.
"""

import io
import re
import shutil
import subprocess
import tarfile
import uuid
from pathlib import PurePosixPath
from typing import Any

IMAGE = "python:3.13-slim"
TEST_SECONDS = 120
PULL_SECONDS = 600
OUTPUT_CHARS = 3000

FILE_FORMAT = (
    "This mission runs the tests for real. In \"deliverable\", start every file "
    "with a line `## File: path/name.py`, then give the whole file in one fenced "
    "code block (use a longer fence if the file itself contains one). Python "
    "only, standard library only. Put unittest files named test_*.py next to "
    "the code.")
TESTER_NOTE = (
    "The harness runs your test files together with the build in a container "
    "right after you answer, and the real result decides this gate. Hand over "
    "only your own files; you cannot replace a file of the build. If an earlier "
    "run failed because a test was wrong, correct that test.")

_FILE = re.compile(r"^#+ File: *`?([^\n`]+?)`? *\n+(`{3,})[^\n`]*\n(.*?)^\2 *$",
                   re.M | re.S)

# Exit codes 125 to 127 mean the container or its shell did not start the tests.
_SCRIPT = (
    "mkdir /tmp/work && tar -xf - -C /tmp/work && cd /tmp/work || exit 125; "
    f"timeout {TEST_SECONDS} python -m unittest > /tmp/output 2>&1; code=$?; "
    f"tail -c {OUTPUT_CHARS} /tmp/output; exit $code")


class TestRunError(Exception):
    """Real test runs were asked for, but this computer cannot do them."""


def read_files(deliverable: Any) -> dict[str, str]:
    """The files in a deliverable, by path. Unsafe paths are left out."""
    files = {}
    if not isinstance(deliverable, str):
        return files
    for name, _, body in _FILE.findall(deliverable.replace("\r\n", "\n")):
        path = PurePosixPath(name.strip())
        if (path.is_absolute() or ".." in path.parts
                or not re.fullmatch(r"[\w./ -]+", str(path))):
            continue
        files[str(path)] = body
    return files


class ContainerRunner:
    def __init__(self) -> None:
        self.engine = next(filter(None, map(shutil.which, ("docker", "podman"))), None)

    def check(self) -> None:
        """Start one container up front, so a mission that cannot run its
        tests stops before it spends anything on a model."""
        if not self.engine:
            raise TestRunError(
                "This mission sets \"run_tests\", which needs Docker or Podman. "
                "Install one, or remove \"run_tests\" to have the tests checked "
                "by reading only.")
        try:
            done = subprocess.run([self.engine, "pull", "-q", IMAGE],
                                  capture_output=True, timeout=PULL_SECONDS)
            # A failed pull is fine when the image is already here.
            code, output = self._container("exit 0", b"")
        except (OSError, subprocess.TimeoutExpired) as e:
            raise TestRunError(f"Could not start a test container: {e}") from e
        if code:
            pull = done.stderr.decode("utf-8", "replace").strip()
            raise TestRunError("Could not start a test container. Is Docker or "
                               f"Podman running? {output or pull}")

    def run(self, files: dict[str, str]) -> dict[str, Any]:
        """Run the unittest files and report what happened."""
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w") as tar:
            for name, text in files.items():
                data = text.encode("utf-8")
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o644
                tar.addfile(info, io.BytesIO(data))
        try:
            code, output = self._container(_SCRIPT, archive.getvalue())
        except (OSError, subprocess.TimeoutExpired) as e:
            return _result(False, False, 0, f"The tests could not be run: {e}", "")
        if code in (125, 126, 127):
            return _result(False, False, 0, "The tests could not be run.", output)
        counted = re.search(r"^Ran (\d+) tests? in ", output, re.M)
        count = int(counted.group(1)) if counted else 0
        if code == 124:
            summary = f"The tests did not finish within {TEST_SECONDS} seconds."
        elif code == 0 and count:
            summary = f"{count} tests ran and all passed."
        elif not count:
            summary = "No test ran. The files may be misnamed or fail to load."
        else:
            summary = f"{count} tests ran and at least one failed."
        return _result(True, code == 0 and count > 0, count, summary, output)

    def _container(self, script: str, data: bytes) -> tuple[int, str]:
        name = f"league-test-{uuid.uuid4().hex[:12]}"
        command = [
            self.engine, "run", "--rm", "-i", "--name", name,
            "--network", "none", "--read-only",
            "--tmpfs", "/tmp:rw,size=256m,mode=1777",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", "65534:65534", "--memory", "512m", "--memory-swap", "512m",
            "--pids-limit", "128", "--cpus", "1",
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HOME=/tmp",
            IMAGE, "sh", "-c", script]
        try:
            done = subprocess.run(command, input=data, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT,
                                  timeout=TEST_SECONDS + 60)
        except subprocess.TimeoutExpired:
            subprocess.run([self.engine, "rm", "-f", name], capture_output=True,
                           timeout=60)
            raise
        return done.returncode, done.stdout.decode("utf-8", "replace").strip()


def _result(ran: bool, passed: bool, count: int, summary: str,
            output: str) -> dict[str, Any]:
    return {"ran": ran, "passed": passed, "tests": count, "summary": summary,
            "output": output[-OUTPUT_CHARS:]}
