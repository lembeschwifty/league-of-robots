"""Mission state: on-disk paper trail for every mission.

A mission run is a plain folder you can read: stage outputs as JSON,
a decision log (ADRs) and a challenge log as Markdown. Keeping state on
disk (no database) keeps the harness portable and inspectable (ADR-002).

v0.3 (ADR-008): finalize() also writes a metered 'cost' block (LLM calls,
input/output tokens, summed from the adapters' per-stage usage), so the
debrief reports cost from data instead of estimates.
"""

import json
import os
import threading
import time
from typing import Any


class MissionState:
    def __init__(self, mission_name: str, run_dir: str):
        self.run_dir = run_dir
        os.makedirs(run_dir, exist_ok=True)
        self._stages_path = os.path.join(run_dir, "stages.json")
        # Incremental paper trail (ADR-011): every stage appends one compact
        # JSON line to stages.jsonl — O(1) per stage instead of rewriting the
        # whole file (the old O(n^2) rewrite). stages.json is still written
        # in full (pretty) at finalize and on load_previous_stages fallback,
        # so nothing that reads it changes shape.
        self._stagesl_path = os.path.join(run_dir, "stages.jsonl")
        self._decisions_path = os.path.join(run_dir, "decisions.md")
        self._challenges_path = os.path.join(run_dir, "challenges.md")
        self._notes_path = os.path.join(run_dir, "harness-notes.md")
        self._lock = threading.Lock()  # design reviews arrive concurrently
        self.meta = {
            "mission": mission_name,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "stages": [],
        }
        if not os.path.exists(self._decisions_path):
            self._append(self._decisions_path, f"# Decision log (ADRs) - {mission_name}\n")
        if not os.path.exists(self._challenges_path):
            self._append(self._challenges_path, f"# Challenge log - {mission_name}\n")

    def load_previous_stages(self) -> dict[str, list[dict[str, Any]]]:
        """Read a previous run's stage history (resume support, ADR-008).

        Prefers stages.json (written at finalize); falls back to the
        incremental stages.jsonl (crash-safe: a run killed before finalize
        still resumes). Missing or corrupt files resume from scratch: resume
        must never crash a mission, only fail to optimize it.
        """
        entries: list[dict[str, Any]] = []
        if os.path.exists(self._stages_path):
            try:
                with open(self._stages_path, encoding="utf-8") as f:
                    entries = json.load(f).get("stages", [])
            except (OSError, json.JSONDecodeError):
                entries = []
        if not entries and os.path.exists(self._stagesl_path):
            try:
                with open(self._stagesl_path, encoding="utf-8") as f:
                    entries = [json.loads(line) for line in f if line.strip()]
            except (OSError, json.JSONDecodeError):
                entries = []
        grouped: dict[str, list[dict[str, Any]]] = {}
        for seq, entry in enumerate(entries):
            if isinstance(entry, dict) and entry.get("stage") and "output" in entry:
                grouped.setdefault(entry["stage"], []).append(
                    {**entry, "seq": seq})
        return grouped

    def record_stage(self, entry: dict[str, Any]) -> None:
        # O(1) durable append; the pretty stages.json is written at finalize.
        with self._lock, open(self._stagesl_path, "a", encoding="utf-8") as f:
            self.meta["stages"].append(entry)
            f.write(json.dumps(entry, separators=(",", ":"),
                               ensure_ascii=False) + "\n")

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

    def record_harness_notes(self, stage: str, notes: list[str]) -> None:
        """What reviewers say about the way of working (ADR-020)."""
        if not notes:
            return
        if not os.path.exists(self._notes_path):
            self._append(self._notes_path,
                         f"# Notes on the harness - {self.meta['mission']}\n")
        self._append(self._notes_path, f"\n## {stage}\n\n"
                     + "".join(f"- {n}\n" for n in notes))

    def cost_summary(self) -> dict[str, Any]:
        """Sum metered usage across every recorded stage (ADR-008)."""
        calls = input_tokens = output_tokens = 0
        for entry in self.meta.get("stages", []):
            usage = (entry.get("output") or {}).get("usage") or {}
            if not usage:
                continue  # adapter failed before metering; count nothing
            if not entry.get("resumed"):
                calls += 1
            input_tokens += int(usage.get("input_tokens", 0) or 0)
            output_tokens += int(usage.get("output_tokens", 0) or 0)
        return {"llm_calls": calls, "input_tokens": input_tokens,
                "output_tokens": output_tokens}

    def finalize(self, status: str) -> None:
        self.meta["status"] = status
        self.meta["cost"] = self.cost_summary()
        self.meta["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with open(self._stages_path, "w", encoding="utf-8") as f:
            json.dump(self.meta, f, indent=2)

    @staticmethod
    def _append(path: str, text: str) -> None:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
