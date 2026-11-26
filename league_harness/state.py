"""Mission state: on-disk paper trail for every mission.

A mission run is a plain folder you can read: stage outputs as JSON,
a decision log (ADRs) and a challenge log as Markdown. Keeping state on
disk (no database) keeps the harness portable and inspectable (ADR-002).
"""

import json
import os
import time
from typing import Any


class MissionState:
    def __init__(self, mission_name: str, run_dir: str):
        self.run_dir = run_dir
        os.makedirs(run_dir, exist_ok=True)
        self._stages_path = os.path.join(run_dir, "stages.json")
        self._decisions_path = os.path.join(run_dir, "decisions.md")
        self._challenges_path = os.path.join(run_dir, "challenges.md")
        self.meta = {
            "mission": mission_name,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "stages": [],
        }
        if not os.path.exists(self._decisions_path):
            self._append(self._decisions_path, f"# Decision log (ADRs) - {mission_name}\n")
        if not os.path.exists(self._challenges_path):
            self._append(self._challenges_path, f"# Challenge log - {mission_name}\n")

    def record_stage(self, entry: dict[str, Any]) -> None:
        self.meta["stages"].append(entry)
        with open(self._stages_path, "w", encoding="utf-8") as f:
            json.dump(self.meta, f, indent=2)

    def record_decision(self, adr_id: str, context: str, options: str,
                        decision: str, consequences: str) -> None:
        self._append(self._decisions_path, (
            f"\n## {adr_id}\n\n- **Context**: {context}\n"
            f"- **Options considered**: {options}\n- **Decision**: {decision}\n"
            f"- **Consequences**: {consequences}\n"
        ))

    def record_challenge(self, challenger: str, challenged: str, question: str,
                         answer: str, outcome: str) -> None:
        self._append(self._challenges_path, (
            f"\n## {challenger} challenges {challenged}\n\n"
            f"- **Question**: {question}\n- **Answer**: {answer}\n"
            f"- **Outcome**: {outcome}\n"
        ))

    def finalize(self, status: str) -> None:
        self.meta["status"] = status
        self.meta["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with open(self._stages_path, "w", encoding="utf-8") as f:
            json.dump(self.meta, f, indent=2)

    @staticmethod
    def _append(path: str, text: str) -> None:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
