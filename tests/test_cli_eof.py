"""Regression test: the human final gate must block gracefully on closed stdin.

Found during the image-decoder-design live mission: `input()` raised EOFError
when stdin was closed (scripted/CI runs), crashing the CLI and losing the
paper-trail summary. Expected behavior: EOF is not an approval, so the
mission blocks with exit code 1 and a clear message, no traceback.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MISSION = {
    "name": "eof-gate-check",
    "description": "Mock mission for the EOF regression test.",
    "interfaces": ["cli"],
    "stages": [
        {"name": "final-gate", "role": "owner",
         "gate": {"type": "human", "prompt": "Release?"}},
    ],
}


class HumanGateEOFTest(unittest.TestCase):
    def test_closed_stdin_blocks_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mission_path = Path(tmp) / "mission.json"
            mission_path.write_text(json.dumps(MISSION), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "league_harness.cli", "run",
                 str(mission_path), "--adapter", "mock", "--out", tmp],
                stdin=subprocess.DEVNULL,
                capture_output=True, text=True, cwd=str(Path(__file__).resolve().parents[1]),
                timeout=60,
            )
            self.assertEqual(proc.returncode, 1, f"stdout={proc.stdout}\nstderr={proc.stderr}")
            self.assertNotIn("Traceback", proc.stderr)
            self.assertIn("blocking", proc.stdout + proc.stderr)
            self.assertIn("blocked", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
