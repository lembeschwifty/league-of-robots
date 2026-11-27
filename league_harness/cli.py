"""Command line interface for the League of Robots agent harness.

Usage:
    python -m league_harness.cli run mission.json [--adapter <name>] [--auto-approve] [--resume] [--out runs/]
    python -m league_harness.cli validate mission.json
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from .adapters import AdapterError
from .model_ports import ADAPTER_REGISTRY
from .pipeline import Pipeline, load_mission


def _prompt_sign_off() -> str:
    """Read the owner's sign-off; closed stdin (EOF) blocks instead of crashing.

    Found in live mission testing: a run whose stdin is closed (CI, scripts,
    redirected input) raised EOFError at the human gate and lost the run
    summary. EOF is not an approval, so it must read as a block.
    """
    try:
        return input("Type APPROVE to sign off (anything else blocks): ")
    except EOFError:
        print("  (no sign-off available: stdin closed; blocking)")
        return ""


def cmd_run(args: argparse.Namespace) -> int:
    try:
        mission = load_mission(args.mission)
    except ValueError as e:
        # A bad spec is an expected user error, not a crash: reject it
        # cleanly (found while making 'interfaces' a required field, ADR-009).
        print(f"invalid mission spec: {e}", file=sys.stderr)
        return 2
    run_dir = str(Path(args.out) / mission["name"])
    Path(run_dir).mkdir(parents=True, exist_ok=True)

    def human_gate(question: str, summary: str) -> bool:
        if args.auto_approve:
            print(f"{question}\n  (auto-approved)")
            return True
        print("\n" + summary + "\n")
        print(question)
        answer = _prompt_sign_off().strip()
        return answer.upper() == "APPROVE"

    try:
        pipeline = Pipeline(mission, run_dir, human_gate, resume=args.resume)
    except AdapterError as e:
        print(f"adapter error: {e}", file=sys.stderr)
        return 2

    result = pipeline.run()
    print(json.dumps({k: v for k, v in result.items() if k != "output"}, indent=2))
    cost = pipeline.state.cost_summary()
    print(f"cost: {cost['llm_calls']} LLM calls, "
          f"{cost['input_tokens']} input tokens, "
          f"{cost['output_tokens']} output tokens")
    print(f"run artifacts: {run_dir}")
    return 0 if result["status"] == "complete" else 1


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        load_mission(args.mission)
    except ValueError as e:
        print(f"invalid mission spec: {e}", file=sys.stderr)
        return 2
    print(f"{args.mission}: valid mission spec")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="league-harness",
                                     description="Orchestrated League of Robots workflows with quality gates")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="run a mission through the pipeline")
    p_run.add_argument("mission")
    p_run.add_argument("--adapter", choices=sorted(ADAPTER_REGISTRY), default=None,
                       help="mock for offline dry runs; any named live backend (see README Adapters)")
    p_run.add_argument("--auto-approve", action="store_true",
                       help="skip interactive human gates (CI / testing only)")
    p_run.add_argument("--resume", action="store_true",
                       help="reuse stages that already passed in this run dir; "
                            "replay only from the first unfinished stage")
    p_run.add_argument("--out", default="runs")
    p_run.set_defaults(func=cmd_run)

    p_val = sub.add_parser("validate", help="validate a mission spec")
    p_val.add_argument("mission")
    p_val.set_defaults(func=cmd_validate)

    args = parser.parse_args(argv)
    if getattr(args, "adapter", None):
        # Let the CLI override the spec's adapter choice, without writing
        # into the mission spec's (possibly read-only) directory.
        with open(args.mission, encoding="utf-8") as f:
            spec = json.load(f)
        spec["adapter"] = args.adapter
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as tf:
            json.dump(spec, tf, indent=2)
            args.mission = tf.name
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
