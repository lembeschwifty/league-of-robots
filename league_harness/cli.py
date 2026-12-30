"""Command line interface for the League of Robots agent harness.

Usage:
    python -m league_harness.cli run mission.json [--adapter <name>] [--auto-approve] [--resume] [--chat] [--out runs/]
    python -m league_harness.cli validate mission.json
    python -m league_harness.cli archive mission.json --run runs/my-mission
    python -m league_harness.cli bots --channels channels.json --tokens bot-tokens.txt [--check]
    python -m league_harness.cli export-prompts --skills-dir ../skills --out prompts [--write]
"""

import argparse
import json
import signal
import sys
import tempfile
from pathlib import Path

from .adapters import AdapterError
from .model_ports import ADAPTER_REGISTRY
from .pipeline import Pipeline, load_mission, resolve_stages
from .test_runner import TestRunError
from . import archive, bots, discord, prompt_export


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


def _model_line(adapter, model: str | None, who: str = "model") -> str:
    """Say up front who answers for the robots, and whether that is billed."""
    if adapter.name == "mock":
        return f"{who}: mock (offline demo, no real work)"
    cfg = adapter.port.resolve_config(model)
    billing = ("runs on this computer" if cfg["is_local"]
               else "billed by your provider")
    return f"{who}: {cfg['model'] or 'default'} via {adapter.name} ({billing})"


def cmd_run(args: argparse.Namespace) -> int:
    try:
        mission = load_mission(args.mission)
    except ValueError as e:
        # A bad spec is an expected user error, not a crash: reject it
        # cleanly (found while making 'interfaces' a required field, ADR-009).
        print(f"invalid mission spec: {e}", file=sys.stderr)
        return 2
    if args.chat:
        mission["chat"] = True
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

    channel = None
    if mission.get("chat"):
        try:
            channel = discord.from_environment(run_dir, mission)
            if channel:
                print(f"team chat: posting to Discord as {channel.check()!r}")
            else:
                print(f"team chat: saved in {run_dir}/chat.jsonl only. To watch "
                      f"it in Discord, set {discord.WEBHOOK_ENV}.")
        except discord.DiscordError as e:
            print(f"team chat: {e}", file=sys.stderr)
            return 2
    try:
        pipeline = Pipeline(mission, run_dir, human_gate, resume=args.resume,
                            chat_listener=channel,
                            archiver=channel and channel.archive)
    except AdapterError as e:
        print(f"adapter error: {e}", file=sys.stderr)
        return 2
    print(_model_line(pipeline.adapter, mission.get("model")))
    for r in pipeline.reviewers:
        print(_model_line(r["adapter"], r["model"], "design reviewer"))
    for n, b in enumerate(pipeline.backups, 1):
        who = f"backup {n} if credit runs out"
        print(_model_line(b["adapter"], b["model"], who) if b["adapter"]
              else f"{who}: {b['label']}, not set up ({b['missing']})")

    try:
        result = pipeline.run()
    except TestRunError as e:
        print(f"test run error: {e}", file=sys.stderr)
        return 2
    finally:
        if channel:
            channel.close()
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


def cmd_archive(args: argparse.Namespace) -> int:
    """Put a mission that already ran in the archive forum."""
    try:
        mission = load_mission(args.mission)
        with open(Path(args.run) / "stages.json", encoding="utf-8") as f:
            entries = json.load(f)["stages"]
        channel = discord.from_environment(args.run, {"name": mission["name"]})
        if not channel or not channel.has_archive:
            raise ValueError(f"set {discord.WEBHOOK_ENV} and "
                             f"{discord.forum_env(discord.ARCHIVE)} first")
        channel.check()
    except (OSError, ValueError, KeyError, discord.DiscordError) as e:
        print(f"archive: {e}", file=sys.stderr)
        return 2
    items = archive.from_run(mission, resolve_stages(mission), entries, args.run)
    for item in items:
        channel.archive(item)
    channel.close()
    print(f"archive: {len(items)} pieces of work handled")
    return 0


def cmd_bots(args: argparse.Namespace) -> int:
    """Check the bots' setup, or keep them online until stopped."""
    try:
        config = bots.load_channels(args.channels)
        tokens = bots.load_tokens(args.tokens)
        if args.check:
            return _check_bots(args.channels, config, tokens)
        # A host ends a program with SIGTERM; leave as properly as with Ctrl+C.
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        print("bots: starting; Ctrl+C stops them", flush=True)
        bots.Program(config, tokens, args.copy,
                     lambda text: print(f"bots: {text}", flush=True)).run()
    except (bots.BotsError, bots.ApiError) as e:
        print(f"bots: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("bots: stopped")
    return 0


def _check_bots(path: str | None, config: dict, tokens: dict[str, str]) -> int:
    team = bots.Bots(config, tokens)
    team.identify()
    problems = team.check()
    for problem in problems:
        print(f"- {problem}")
    if problems:
        print(f"bots: {len(problems)} thing(s) left to do, then run this again")
        return 1
    if not config.get("owner_id"):
        owner = team.find_owner()
        if not owner:
            print("bots: no forum post by the owner_username in the channels file "
                  "was found", file=sys.stderr)
            return 2
        try:
            answer = input(f"Is {owner['username']} (number {owner['id']}) your "
                           "Discord account? Only it can veto. Type yes: ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("bots: not confirmed, so nothing was saved")
            return 1
        if path:
            bots.save_owner(path, owner["id"])
        else:
            print(f"bots: set {discord.OWNER_ENV} to {owner['id']}")
    print(f"bots: everything is ready for {', '.join(m.name for m in team.members)}")
    return 0


def cmd_export_prompts(args: argparse.Namespace) -> int:
    try:
        report = prompt_export.export(
            args.skills_dir, args.out,
            write=args.write, pattern=args.pattern or prompt_export.default_pattern(),
        )
    except ValueError as e:
        # Bad input is an expected user error, not a crash (CLI convention).
        print(f"export-prompts: {e}", file=sys.stderr)
        return 2
    drift = prompt_export.has_drift(report)
    if not report["de_personalized"]:
        print("de-personalization: SKIPPED (no pattern configured; "
              "set the OWNER_NAME env var or pass --pattern)")
    print(f"prompts: {len(report['added'])} added, {len(report['changed'])} changed, "
          f"{len(report['unchanged'])} unchanged, {len(report['removed'])} removed "
          f"(in {args.out}; {'written' if args.write else 'check-only'})")
    for kind in ("added", "changed", "removed"):
        for name in report[kind]:
            print(f"  {kind}: {name}")
    if drift and not args.write:
        print("drift detected: re-run with --write to refresh the packs",
              file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="league-harness",
                                     description="Orchestrated League of Robots workflows with quality gates")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="run a mission through the pipeline")
    p_run.add_argument("mission")
    p_run.add_argument("--adapter", choices=sorted(ADAPTER_REGISTRY), default=None,
                       help="default: the mission's own adapter, else LEAGUE_ADAPTER, "
                            "else anthropic (Claude). Use mock for offline dry runs")
    p_run.add_argument("--auto-approve", action="store_true",
                       help="skip interactive human gates (CI / testing only)")
    p_run.add_argument("--resume", action="store_true",
                       help="reuse stages that already passed in this run dir; "
                            "replay only from the first unfinished stage")
    p_run.add_argument("--chat", action="store_true",
                       help="let the robots talk to each other between steps "
                            "(extra model calls); set LEAGUE_DISCORD_WEBHOOK to "
                            "watch in Discord")
    p_run.add_argument("--out", default="runs")
    p_run.set_defaults(func=cmd_run)

    p_val = sub.add_parser("validate", help="validate a mission spec")
    p_val.add_argument("mission")
    p_val.set_defaults(func=cmd_validate)

    p_arc = sub.add_parser(
        "archive", help="put a mission that already ran in the Discord archive")
    p_arc.add_argument("mission")
    p_arc.add_argument("--run", required=True,
                       help="the mission's run folder, with its stages.json")
    p_arc.set_defaults(func=cmd_archive)

    p_bots = sub.add_parser(
        "bots", help="keep the robots' own Discord bots online (no model calls)")
    p_bots.add_argument("--channels",
                        help="JSON file with your server, channels and post links; "
                             "default: its text in LEAGUE_DISCORD_CHANNELS")
    p_bots.add_argument("--tokens",
                        help="text file with LEAGUE_DISCORD_BOT_<NAME>=token lines; "
                             "default: the environment")
    p_bots.add_argument("--copy", choices=sorted(bots.COPIES), default="local",
                        help="'hosted' stands by and takes over when the local "
                             "copy goes silent")
    p_bots.add_argument("--check", action="store_true",
                        help="say what is missing in the setup; posts nothing")
    p_bots.set_defaults(func=cmd_bots)

    p_exp = sub.add_parser(
        "export-prompts",
        help="export League role skills as portable prompts/<role>.md packs "
             "(diff-gated; the Vibe skills stay canonical)")
    p_exp.add_argument("--skills-dir", required=True,
                       help="directory containing league-*/SKILL.md skills")
    p_exp.add_argument("--out", default="prompts",
                       help="pack output directory (default: prompts)")
    p_exp.add_argument("--write", action="store_true",
                       help="write packs; default is check-only (exit 1 on drift)")
    p_exp.add_argument("--pattern",
                       help="de-personalization pattern (regex); "
                            "defaults to the OWNER_NAME env var")
    p_exp.set_defaults(func=cmd_export_prompts)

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
