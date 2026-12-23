# Prompt Packs

The League role skills live as Vibe skills and stay **canonical** there.
This page documents the portable export of those skills as
provider-agnostic prompt packs under `prompts/`, usable with any backend:
frontier APIs, local models (Ollama, llama.cpp, vLLM), or aggregators.

This is cross-platform roadmap Phase 3 (ADR-013 in
[architecture.md](architecture.md)).

## The export command

```bash
# check-only (default): report drift, write nothing, exit 1 on drift
python -m league_harness.cli export-prompts --skills-dir <skills> --out prompts

# write: refresh packs whose content changed, remove stale packs
python -m league_harness.cli export-prompts --skills-dir <skills> --out prompts --write
```

Behavior:

- **Diff-gated**: an unchanged pack is never touched (its mtime is
  preserved); a changed skill updates only its own pack; a pack whose skill
  disappeared is removed. `--check` (the default) writes nothing and exits
  `1` when drift exists, so a CI job can enforce pack freshness.
- **De-personalization**: exported packs contain no personal names; every
  occurrence is replaced with the generic "the mission owner" wording. The
  forbidden pattern is runtime configuration only (the `OWNER_NAME` env var
  or `--pattern`), never embedded in the code or the repo. Unconfigured means
  a visible `SKIPPED` line, not a silent pass.
- **Transform**: the Vibe-runtime wrapper lines (base-directory notes,
  lazy-mount instructions) are stripped, and the frontmatter is normalized to
  single-line `name:` / `description:` keys. Each pack carries a provenance
  header pointing back to its canonical skill.

## Shipped packs

| Pack | Role |
| --- | --- |
| `prompts/league-supervisor-bender.md` | Supervisor: runs the show, delegates, reports |
| `prompts/league-architect-borax.md` | Architect: requirements, stack, design, ADRs |
| `prompts/league-implementer-clamps.md` | Implementer: writes the code |
| `prompts/league-watchdog-farnsworth.md` | Build watchdog: live issue notation with repro steps |
| `prompts/league-tester-tinny-tim.md` | Tester: unit/integration tests, self-consistent assertions |
| `prompts/league-reviewer-robot-santa.md` | Code reviewer: quality, correctness, verify-by-read-back |
| `prompts/league-security-url.md` | Security auditor: OWASP, dependency inspection |
| `prompts/league-ux-calculon.md` | UX/UI designer: accessibility, computed contrast ratios |
| `prompts/league-qa-eddie.md` | QA lead: evidence-backed GO/NO-GO verdicts |
| `prompts/league-uat-fry.md` | UAT: real user journeys, standard + edge-case personas |
| `prompts/league-techwriter-robot-1-x.md` | Technical writer: docs only when appropriate |
| `prompts/league-devops-flexo.md` | DevOps: releases, reproducible builds, fail-fast |
| `prompts/league-investigate.md` | Investigation quick-fire command |
| `prompts/league-blind-joe.md` | Independent reviewer: hallucination and smell detection |
| `prompts/league-don-bot.md` | Anti-bloat and output-integrity inspector |
| `prompts/league-underboss-joey.md` | Second in command: veto authority over the inspector |
| `prompts/league-devil-robot-devil.md` | Adversarial devil's advocate |
| `prompts/league-preacherbot.md` | Document nagger: spelling and comprehension review, clarity rating, League sermon |
| `prompts/league-janitor-hedonismbot.md` | Janitor: sweeps leftover run artifacts, scratch and temp files when garbage exists; manifest first, durable files never touched |
| `prompts/league-orchestrator-izac.md` | Orchestrator: synchronizes and orchestrates all members alongside the supervisor (Bender decides, iZac keeps the room in sync) |
| `prompts/league-high-council.md` | The Robot Elders: recommend models and packages; the closing step of every mission (ADR-017) |

## Using a pack with any backend

A pack is a plain Markdown system prompt. Feed it as the system message on
any chat-completions-style endpoint (or the equivalent for the backend of
your choice):

```bash
curl http://localhost:11434/api/chat -d '{
  "model": "llama3",
  "messages": [
    {"role": "system", "content": "<contents of prompts/league-supervisor-bender.md>"},
    {"role": "user", "content": "Draft a plan for the mission"}
  ]
}'
```

Or assign packs per role in a mission spec and run them through the harness
pipeline with any of the registered model adapters (see the README
**Adapters** section).

## How missions use the packs

Built-in roles load their pack from `prompts/` on every run (ADR-016). The
harness sends the persona, role contract and professional standards, and adds
its own copy of the standing orders. Set `"prompts": "short"` in a mission
spec for the one-paragraph prompts in `league_harness/agents.py`. A role
re-prompted under the mission's `"roles"` key uses that prompt instead. Each
entry in the run's `stages.jsonl` records which prompt was used.

Members without a built-in role (for example Blind Joe or the Don Bot) are
not loaded automatically.

## Regenerating the shipped packs

**Before the next export:** the packs of URL, Robot 1-X and the Robot Devil
hold rules that their skills currently lack (checked 2026-12-23). An export
with `--write` would drop them, so add them to the skills first.

The committed `prompts/` directory is an export snapshot. After editing any
canonical Vibe skill, re-run the export with `--write` (and `OWNER_NAME` set)
and commit the refreshed packs together with the skill change, so the drift
check stays green.
