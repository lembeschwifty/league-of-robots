# League of Robots — Agent Harness

An agent harness that runs tasks through the League of Robots as an **orchestrated
workflow with quality gates**: role-sequenced stages, gate-checked handoffs,
bounce-back on failure, an on-disk paper trail, and a human sign-off gate that
nothing gets past.

Zero dependencies — Python 3 standard library only.

## Quick start

```bash
# Dry run (mock agents, no API key needed)
python -m league_harness.cli run examples/missions/example-mission.json

# Validate a mission spec
python -m league_harness.cli validate examples/missions/example-mission.json

# Real run against the Mistral API (needs MISTRAL_API_KEY; optional MISTRAL_MODEL)
export MISTRAL_API_KEY=...
python -m league_harness.cli run examples/missions/example-mission.json --adapter mistral

# Run the tests
python -m unittest discover -s tests
```

## What a mission looks like

A mission is a JSON file: a description, an ordered list of stages (each handled
by a League role), and a gate per stage:

```json
{
  "name": "my-mission",
  "description": "Build the thing.",
  "max_iterations": 3,
  "stages": [
    {"name": "architect", "role": "architect", "task": "Design it."},
    {"name": "implementer", "role": "implementer", "task": "Build it."},
    {"name": "test", "role": "tester",
     "gate": {"type": "require_flag", "flag": "tests_passed", "bounce_to": "implementer"}},
    {"name": "final-gate", "role": "owner",
     "gate": {"type": "human", "prompt": "Release the mission deliverables?"}}
  ]
}
```

Omit `stages` entirely to use the built-in default pipeline
(architect → implementer → test → review → security → qa → release-prep → final-gate).

## Roles

| Role key | Member | Does |
|---|---|---|
| `supervisor` | Bender | coordinates the pipeline, tracks acceptance criteria |
| `architect` | The Borax Kid | design, requirements, ADRs |
| `implementer` | Clamps | builds exactly what was approved |
| `tester` | Tinny Tim | tests every acceptance criterion |
| `reviewer` | Robot Santa | code quality verdict GO/NO-GO |
| `security` | URL | dependency/injection/secrets/config audit |
| `ux` | Calculon | usability + WCAG 2.2 AA when there is a UI |
| `qa` | Malfunctioning Eddie | end-to-end go/no-go before release prep |
| `devops` | Flexo | portable release preparation |
| `techwriter` | Robot 1-X | docs when appropriate, sufficiency-checked |
| `owner` | Mission Owner | the human final gate: explicit sign-off |

The `owner` role is a generic default: whoever runs the harness is the owner,
and no release happens without their typed APPROVE.

## Gate types

| Type | Passes when | Use for |
|---|---|---|
| `always` | unconditional | informational stages |
| `require_flag` | output flag is `true` (e.g. `tests_passed`) | test stages |
| `require_verdict` | output verdict matches (e.g. `GO`) | review, security, QA |
| `human` | the owner explicitly types APPROVE | the final release gate |

Every gate can name a `bounce_to` stage: on failure, the pipeline routes the work
back there with the findings as feedback, up to `max_iterations`, then blocks.

**Live-run lesson:** define gate-flag semantics explicitly in the stage task
(e.g., "set tests_passed=true if the plan is complete and executable"). Real
agents interpret flags literally; ambiguous flags cause legitimate blocks.

## Run artifacts (the paper trail)

Each run writes a folder you can read:

- `stages.json` — full mission state, every stage output and attempt
- `decisions.md` — decision log (ADR-style: context, options, decision, consequences)
- `challenges.md` — peer-challenge rounds (question, answer, outcome)

## Adapters

- `mock` (default) — deterministic offline agents; supports `simulate_failures`
  to test failure routing. Great for CI.
- `mistral` — calls api.mistral.ai; config via `MISTRAL_API_KEY`,
  `MISTRAL_MODEL` (default `mistral-large-latest`), `MISTRAL_BASE_URL`.
  Requests are paced (1s+ intervals), rate limits and socket timeouts retried
  with backoff, and reasoning-model content lists (thinking/text parts) are
  normalized to plain text.

## Repository

Standard git repository. If the `git` binary is unavailable (e.g. in a
restricted sandbox), `tools/make_git_repo.py` creates the object store by hand
(zlib + SHA-1, stdlib only); the result is a normal repository any git client
can read, clone and extend.

## Project history

- `docs/architecture.md` — components and ADR-001..006
- `docs/session-log-2026-11-26.md` — record of the founding session

## Safety rule

`--auto-approve` is for CI and testing only. A human gate without it pauses and
requires typing APPROVE. Nothing releases without that sign-off.
