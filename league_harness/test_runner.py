"""Real test runs (ADR-018): the harness runs the tests the robots wrote.

The code comes from a model, so it only ever runs sealed off: no network, no
access to the owner's files, no privileges, and limits on memory, processes
and time. SandCastle does the sealing where it is available (Linux), otherwise
a Docker or Podman container. Without any of them nothing is run.
"""

import io
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import uuid
from pathlib import Path, PurePosixPath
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
    "The harness runs your test files together with the build in a sandbox "
    "right after you answer, and the real result decides this gate. Hand over "
    "only your own files; you cannot replace a file of the build. If an earlier "
    "run failed because a test was wrong, correct that test.")

_FILE = re.compile(r"^#+ File: *`?([^\n`]+?)`? *\n+(`{3,})[^\n`]*\n(.*?)^\2 *$",
                   re.M | re.S)

_UNPACK = "mkdir /tmp/work && tar -xf - -C /tmp/work && cd /tmp/work || exit 125; "
_TEST = (
    f"timeout {TEST_SECONDS} python3 -m unittest > /tmp/output 2>&1; code=$?; "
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


class Runner:
    """Runs the tests in a sandbox. Subclasses say how to start one."""

    # Exit codes that mean the sandbox itself failed, not the tests.
    not_started = (125, 126, 127)

    def check(self) -> None:
        raise NotImplementedError

    def _start(self, files: dict[str, str]) -> tuple[int, str]:
        raise NotImplementedError

    def run(self, files: dict[str, str]) -> dict[str, Any]:
        """Run the unittest files and report what happened."""
        try:
            code, output = self._start(files)
        except (OSError, subprocess.SubprocessError) as e:
            return _result(False, False, 0, f"The tests could not be run: {e}", "")
        if code in self.not_started:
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


class SandCastleRunner(Runner):
    """SandCastle, the League's own sandbox: Linux, nothing to download."""

    not_started = (2, 125, 126, 127)  # 2: SandCastle refused the run

    def __init__(self, command: list[str], home: str | None = None) -> None:
        self.command, self.home = command, home

    def check(self) -> None:
        try:
            code, output = self._sandbox("python3 -c pass", {})
        except (OSError, subprocess.SubprocessError) as e:
            code, output = 2, str(e)
        if code:
            raise TestRunError(
                "SandCastle could not start a sandbox here. Its \"probes\" "
                f"command shows why. {output}")

    def _start(self, files: dict[str, str]) -> tuple[int, str]:
        return self._sandbox(_TEST, files)

    def _sandbox(self, script: str, files: dict[str, str]) -> tuple[int, str]:
        with tempfile.TemporaryDirectory(prefix="league-test-") as folder:
            work = Path(folder, "work")
            work.mkdir()
            for name, text in files.items():
                path = work / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8", newline="")
            # Outside the work folder, so the tested code cannot see it.
            spec = Path(folder, "sandcastle.json")
            spec.write_text(json.dumps({
                "version": 1, "workdir": "work", "network": {"mode": "off"},
                "limits": {"memory_mb": 1024, "file_size_mb": 64,
                           "processes": 512, "core_mb": 0},
                "env": {"set": {"PYTHONDONTWRITEBYTECODE": "1"}}}), encoding="utf-8")
            env = dict(os.environ)
            if self.home:
                env["PYTHONPATH"] = self.home
            process = subprocess.Popen(
                [*self.command, "run", "--spec", str(spec), "--", "sh", "-c", script],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, env=env, start_new_session=True)
            try:
                output = process.communicate(timeout=TEST_SECONDS + 60)[0]
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
                raise
        return process.returncode, output.decode("utf-8", "replace").strip()


def find_runner() -> Runner:
    """SandCastle if it can be used here, otherwise a container. A checkout
    of SandCastle is found through SANDCASTLE_HOME, an installed one on PATH."""
    if platform.system() == "Linux":
        home = os.environ.get("SANDCASTLE_HOME")
        if home:
            return SandCastleRunner([sys.executable, "-m", "sandcastle.cli"], home)
        command = shutil.which("sandcastle")
        if command:
            return SandCastleRunner([command])
    return ContainerRunner()


class ContainerRunner(Runner):
    def __init__(self) -> None:
        self.engine = next(filter(None, map(shutil.which, ("docker", "podman"))), None)

    def check(self) -> None:
        """Start one container up front, so a mission that cannot run its
        tests stops before it spends anything on a model."""
        if not self.engine:
            raise TestRunError(
                "This mission sets \"run_tests\", which needs a sandbox: "
                "SandCastle on Linux (set SANDCASTLE_HOME to its folder), "
                "Docker or Podman. Without one, remove \"run_tests\" to have "
                "the tests checked by reading only.")
        try:
            done = subprocess.run([self.engine, "pull", "-q", IMAGE],
                                  capture_output=True, timeout=PULL_SECONDS)
            # A failed pull is fine when the image is already here.
            code, output = self._container("exit 0", b"")
        except (OSError, subprocess.SubprocessError) as e:
            raise TestRunError(f"Could not start a test container: {e}") from e
        if code:
            pull = done.stderr.decode("utf-8", "replace").strip()
            raise TestRunError("Could not start a test container. Is Docker or "
                               f"Podman running? {output or pull}")

    def _start(self, files: dict[str, str]) -> tuple[int, str]:
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w") as tar:
            for name, text in files.items():
                data = text.encode("utf-8")
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o644
                tar.addfile(info, io.BytesIO(data))
        return self._container(_UNPACK + _TEST, archive.getvalue())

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
