# League of Robots — Agent Harness

<p align="center"><img src="docs/IMG_9736.webp" alt="League of Robots logo" width="320"></p>

This agent harness organizes a team of AI assistants — each with a specific job —
to complete a task for you on any of 11 model backends (including free local
models), checks their work at quality gates on every step, records every
decision, challenge and measured cost in an on-disk paper trail, and exports
its 18 roles as portable prompt packs — and it never finishes anything
without asking you for a final OK.

It was built for people who want AI to do more of the work, but want quality
checks and a human decision at the end, not just a one-shot answer.

## Why use the League of Robots?

The highlights, from using it on real missions:

1. **Nothing ships without your typed `APPROVE`.** Every run ends at a human
   gate; a blocked release leaves nothing deployed.
2. **Failed work goes back, not forward.** Quality gates bounce problems to
   the right specialist with findings attached, up to a retry budget, then
   block loudly instead of shipping something broken.
3. **You get a full paper trail.** Per-stage records with retries,
   ADR-style decisions, peer-challenge rounds, and a post-deployment
   debrief that reports *measured* cost, not estimates.
4. **Free to try, nothing to install.** Stdlib-only Python; the mock
   adapter runs the whole pipeline offline with zero keys before you
   ever spend a cent.
5. **No vendor lock-in.** The same roles run on 11 backends, including
   free local models (Ollama, vLLM, llama.cpp) via env-var config.
6. **Prototype-first, by design.** It asks you to sign off on the target
   interfaces and review a prototype *before* any production code exists.
7. **Costs stay visible and bounded.** Metered tokens per stage, a lite
   profile for small jobs, per-stage model tiering, context trimming,
   and `--resume` to continue a blocked run without paying twice.
8. **It verifies itself.** 130 tests plus CI on every push and PR, and
   standing rules (changelog, de-personalization) enforced mechanically
   by that same CI.

---

## How it works

You describe a task in a small text file (a "mission"). The program walks it
through a team of specialists, one step at a time. Each step is a different
role, and between the steps are **quality gates**: checkpoints that either
pass the work along or send it back to be fixed.

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"system-ui,-apple-system,sans-serif","fontSize":"16px","lineColor":"#57606a"}}}%%
flowchart TD
    accTitle: League of Robots mission flow
    accDescr: You describe a task. The AI team plans it and builds a small prototype, which you approve or send back. After approval the team builds the full work, which must pass tests, code review, security, quality and real-user checks; a failed check sends the work back to the build to be fixed. You then give the final sign-off by typing APPROVE: approval completes the mission and a full mission report is written; anything else blocks the run and nothing ships.
    A["You write what you want done"]:::work --> B["The team plans it and builds a<br/>small prototype first"]:::work
    B --> C{"Happy with the plan<br/>and the prototype?"}:::you
    C -- "Not yet" --> B
    C -- "Yes, approved" --> D["The team builds<br/>the full thing"]:::work
    D --> E{"All checks pass? (tests,<br/>code review, security, quality,<br/>real-user testing)"}:::check
    E -- "A problem is found" --> D
    E -- "Yes" --> F{"Your final sign-off?<br/>you type APPROVE"}:::you
    F -- "Anything else" --> G["Blocked:<br/>nothing ships"]:::bad
    F -- "APPROVE" --> H["Done! A full mission report<br/>is written for you"]:::done
    classDef work fill:#e0f2fe,stroke:#0369a1,stroke-width:2px,color:#0c4a6e;
    classDef you fill:#fef9c3,stroke:#a16207,stroke-width:2px,color:#713f12;
    classDef check fill:#dcfce7,stroke:#15803d,stroke-width:2px,color:#14532d;
    classDef done fill:#ede9fe,stroke:#7c3aed,stroke-width:2px,color:#4c1d95;
    classDef bad fill:#fee2e2,stroke:#b91c1c,stroke-width:2px,color:#7f1d1d;
```

Node colors, paired with labels: **blue = team work** · **yellow = your
decision** · **green = quality checks** · **purple = done** · **red =
blocked**. Screen-reader description: Mermaid `accTitle`/`accDescr` are
embedded in the diagram; the prose above and below describes the same flow.

**If any check fails, the work goes back to be fixed, not forward to be
shipped — and the release gate is always a person: you.**

Curious how the stages, gates and backends work in detail? The full
deep dive — including a runnable demo mission — is on the
[GitHub Pages site](https://lembeschwifty.github.io/league-of-robots/).

## What a run looks like

Every run prints one status line per stage, then stops at the final gate and
waits for your typed sign-off. After your sign-off, the debrief stage files
the post-deployment record: what happened end to end, which issues were
found and solved, the total cost to deploy, and recommendations.

<details>
<summary><strong>See a full run's output</strong></summary>

```text
Mission: example-mission
- architect: Requirements clarified, design produced, acceptance criteria defined.
- implementer: Feature implemented per the approved design; deviations: none.
- test: All acceptance-criteria tests written and passing.
- review: Code review clean: quality, correctness, maintainability all check out.
- security: Audit clean: no vulnerable dependencies, injection risks, secrets or misconfigurations found.
- qa: End-to-end verification of every reported feature complete.
- uat: UAT complete: standard and edge-case user journeys pass with per-scenario verdicts.
- release-prep: Release prepared: build and packaging verified, portable, deploy-ready pending sign-off.
- final-gate: Stage complete.

[final-gate] Release the mission deliverables?
Type APPROVE to sign off (anything else blocks): APPROVE
{
  "status": "complete",
  "stage": null
}
```

</details>

<details>
<summary><strong>A real send-back: a test failure caught by a gate</strong></summary>

```text
step order: architect -> interface-signoff -> prototype -> prototype-review -> implementer -> test -> implementer -> test -> review -> security -> qa -> uat -> release-prep -> final-gate -> debrief
outcome:    complete
```

Notice `test -> implementer -> test`: the gate caught the failure, returned the
work to the implementer with the findings, and re-checked it. If the problem
can't be fixed after a few tries, the mission stops instead of shipping
something broken.

</details>

## Trying it yourself

You need Python 3.10 or newer (CI verifies 3.11/3.12/3.13; 3.10 is past
end-of-life, so prefer 3.11+). That is the only requirement; there is
nothing to install.

Open a terminal in this folder:

```bash
# Watch a full run, no accounts or keys needed (offline demo mode)
python -m league_harness.cli run examples/missions/example-mission.json

# Check that a mission file is valid before running it
python -m league_harness.cli validate examples/missions/example-mission.json

# Run the automated tests (130 of them; CI runs them on every push and PR)
python -m unittest discover -s tests

# Small task? Run the lite profile instead of the full bench
python -m league_harness.cli run examples/missions/lite-mission.json

# A run got blocked at your gate? Resume where it left off (passed stages
# are reused; sign-off is always re-asked)
python -m league_harness.cli run mission.json --resume
```

During the run, the program pauses at the final gate. Type `APPROVE` to
finish, or anything else to stop. To use your own task: copy the example
mission file, change `"description"`, and run it.

## The team and what each member does

| Role | Member | Their job |
|---|---|---|
| `architect` | The Borax Kid | figures out what to build and how |
| `implementer` | Clamps | builds it |
| `tester` | Tinny Tim | writes and runs tests |
| `reviewer` | Robot Santa | judges code quality (GO or NO-GO) |
| `security` | URL | checks for security problems |
| `qa` | Malfunctioning Eddie | final end-to-end quality verdict |
| `uat` | Fry | user acceptance testing: standard and edge-case users (GO or NO-GO) |
| `devops` | Flexo | packages a release, deploys nothing |
| `ux` | Calculon | design checks, when the work has a user interface |
| `techwriter` | Robot 1-X | documentation, when appropriate |
| `supervisor` | Bender | coordinates the whole run; convenes the debrief |
| `owner` | You | the final gate: your typed APPROVE |

Fry walks end-to-end journeys as a standard user and as edge-case users
(first-timers, unusual input, empty states, interruptions), with a
pass / pass-with-concerns / fail verdict per scenario. Tinny Tim verifies
the code, Eddie the features; Fry that it works for humans.

## After each run: the paper trail

Every run writes a folder you can open and read — what every step said and
did (including retries), the important choices with reasons, and where team
members questioned each other's decisions. A run folder is named after the
mission (`runs/my-mission/` by default, or wherever `--out` points):

```text
runs/my-mission/
  stages.json      every stage output, with attempts and gate results
  decisions.md     ADR-style entries: context, options, decision, consequences
  challenges.md    peer-review rounds: question, answer, outcome
```

The last recorded stage of a completed run is the debrief. It only runs
after your sign-off: a blocked release has no debrief.

## Connecting real AI (optional)

Offline demo mode is the default and needs nothing. To have a real Mistral AI
model do the thinking instead:

```bash
export MISTRAL_API_KEY=your-key-here        # from console.mistral.ai
python -m league_harness.cli run examples/missions/example-mission.json --adapter mistral
```

The program deliberately spaces out its API calls and waits politely when the
service asks it to slow down. Optional settings: `MISTRAL_MODEL` and
`MISTRAL_BASE_URL`.

Ten more backends are one flag away — including free local models
(`--adapter ollama`, or any OpenAI-compatible endpoint): full configuration
for all 11 is on the [GitHub Pages site](https://lembeschwifty.github.io/league-of-robots/#adapters).

---

# Technical reference

Details for developers, below the plain-language part.
## Mission spec format

A mission is a JSON file: `name`, `description`, and the required
`interfaces` (a list of `ui` and/or `cli`: what this build targets — the
interface sign-off gate presents it), plus optional `max_iterations`
(default 3), `adapter` (any of the 11 registered names — see
[the site](https://lembeschwifty.github.io/league-of-robots/#adapters)), `simulate_failures` (mock adapter testing),
`profile` (`full`, the default, or `lite`), and either `stages` or a
`profile` (never both). Omit both to use the default pipeline shown above.

```json
{
  "name": "my-mission",
  "description": "Build the thing.",
  "interfaces": ["cli"],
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

Mission names are validated (letters, digits, `-`, `_`, `.`; no path
characters) because the name becomes a directory. Duplicate stage names and
unknown roles are rejected up front. Adapters return a JSON object with
`summary`, `verdict`, `passed`, `tests_passed`, `findings`, `decisions`,
`challenges`, and `artifacts`; decisions are recorded ADR-style, challenges
as peer-review rounds.

## Gate types

| Type | Passes when | Typical use |
|---|---|---|
| `always` | unconditionally | informational stages (the debrief) |
| `require_flag` | a named boolean field is `true` | test stages (`tests_passed`) |
| `require_verdict` | the output verdict matches (e.g. `GO`) | review, security, QA, UAT |
| `human` | the owner types APPROVE at the prompt | the final release gate |

A failed gate with a `bounce_to` routes the findings back to that stage as
feedback, up to `max_iterations`, then blocks. A failed gate without
`bounce_to` blocks immediately.

**Field-tested lesson:** define what gate flags mean in the stage task text
(e.g. "set tests_passed=true only when all tests are written AND passing").
Real models read flags literally; ambiguous definitions cause legitimate
blocks.

## Default pipeline (what runs when you omit `stages`)

| # | Stage | Role | Gate | Bounces to |
|---|---|---|---|---|
| 1 | architect | architect | none | - |
| 2 | interface-signoff | owner | `human` (your typed `APPROVE`) | - |
| 3 | prototype | implementer | none | - |
| 4 | prototype-review | owner | `human` (your typed `APPROVE`) | - |
| 5 | implementer | implementer | `always` | - |
| 6 | test | tester | `require_flag` (`tests_passed`) | implementer |
| 7 | review | reviewer | `require_verdict` (`GO`) | implementer |
| 8 | security | security | `require_verdict` (`GO`) | implementer |
| 9 | qa | qa | `require_verdict` (`GO`) | architect |
| 10 | uat | uat (Fry) | `require_verdict` (`GO`) | implementer |
| 11 | release-prep | devops | none | - |
| 12 | final-gate | owner | `human` (your typed `APPROVE`) | - |
| 13 | debrief | supervisor (Bender) | `always` (informational) | - |

Stages 7 and 8 share `parallel_group: "audit"` and run **concurrently**
(ADR-011): one round trip instead of two. Stages 2-4 are the prototype-first
gates (ADR-009): before any build code is generated, you sign off on the
declared target interfaces (`interfaces`) and review a prototype; rejected
sign-offs block the run, and `--resume` replays from there. The debrief runs
only after the human gate passes and can never block the mission (ADR-007).

Default settings when the mission spec does not say otherwise:

| Setting | Default | Notes |
|---|---|---|
| `max_iterations` | 3 | retry budget per stage before the mission blocks |
| `adapter` | `mock` | offline, deterministic; or any live backend: `mistral`, `anthropic`, `google`, `ollama`, `openai-compat`, `openclaw`, `qwen`, `deepseek`, `glm`, `kimi` (see [Adapters](#adapters)) |
| `profile` | `full` | `lite` for small missions (10 stages) |
| `context_budget` | 4000 chars | context given to a stage: recent output verbatim, older stages as summaries |
| stage `model` / mission `model` | none | per-stage model tiering, passed to any live adapter's port |
| `MISTRAL_MODEL` | `mistral-large-latest` | fallback when no model is set |
| API pacing | 1 request / second minimum | 429/5xx and socket timeouts retried with backoff |


## Going deeper

The full technical deep dive lives on the GitHub Pages site:
**<https://lembeschwifty.github.io/league-of-robots/>** — every adapter's
configuration (all 11 backends, streaming, capability negotiation), the
portable prompt packs, cost controls, the complete ADR record, all 130
tests per suite, and two complete demo runs you can reproduce offline
with zero keys: a happy-path build of a small CLI tool, and the same run
where a quality gate catches a failing test and bounces it back.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | mission complete (every gate passed, including your sign-off, and the debrief was recorded) |
| 1 | mission blocked: a gate failed without a bounce target, `max_iterations` was exceeded, or sign-off was not given |
| 2 | invalid mission spec: the mission file failed validation (bad gates, duplicate stages, unknown roles, missing `interfaces`); the CLI prints a clean error instead of a traceback |

## Safety rules

`--auto-approve` skips interactive sign-off and is for CI and testing only.
Nothing is ever published, deployed, or released without the owner's explicit
approval.

## Repository map

- `docs/architecture.md` - component layout and the thirteen ADRs
- `docs/readme-standard.md` - the README standard every League-built project drafts its README with
- `docs/testing.md` - the complete testing and verification record: suites, verification history, live-run validation, CI, honest limits
- `docs/index.html` - the GitHub Pages deep dive: pipeline, adapters, prompt packs, cost controls, ADRs, tests, and the demo runs
- `docs/prompts.md` - the portable prompt packs: pack list and per-backend usage
- `prompts/` - the 18 shipped provider-agnostic role packs (cross-platform Phase 3, ADR-013)
- `.github/workflows/tests.yml` - CI: the full test suite on every push and pull request (Python 3.11/3.12/3.13)
- `docs/phases.md` - the League's mission phases, with the phase picture (`docs/phases-diagram.svg`, light and dark variants)
- `docs/session-log-2026-11-26.md` - the full record of the founding session
- `tools/make_git_repo.py` - stdlib fallback that hand-builds a valid `.git` object store where the git binary is unavailable

---

*Documentation owner: Robot 1-X, League of Robots. Last verified against
v0.6.0 + Unreleased (130 tests across 10 suites, counted per suite in the
source; test table, ADR list, default pipeline, cost controls, prompt
packs, CI and the testing record verified against the source on 2026-11-29;
lean pass applied the same day — facts unchanged, wording and layout only).
Feedback: open an issue in this repository.*
