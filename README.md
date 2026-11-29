# League of Robots — Agent Harness

<p align="center"><img src="docs/IMG_9736.webp" alt="League of Robots logo" width="320"></p>

This agent harness organizes a team of AI assistants — each with a specific job —
to complete a task for you on any of 11 model backends (including free local
models), checks their work at quality gates on every step, records every
decision, challenge and measured cost in an on-disk paper trail, and exports
its 20 role packs as portable prompt packs — and it never finishes anything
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
8. **It verifies itself.** 147 tests plus CI on every push and PR, and
   standing rules (changelog, de-personalization) enforced mechanically
   by that same CI.

---

## How it works

You describe a task in a small text file (a "mission"). The program walks it
through a team of specialists, one step at a time. Each step is a different
role, and between the steps are **quality gates**: checkpoints that either
pass the work along or send it back to be fixed.

<details>
<summary><strong>Show the mission flow diagram</strong></summary>

<p align="center"><img src="docs/mission-flow.svg" alt="Mission flow diagram: you describe a task; the team plans it and builds a prototype; you approve it; the team builds the full work; tests, review, security, quality and real-user checks must all pass, and any failed check sends the work back to the build; you then type APPROVE to finish the mission, which ends with a written mission report — anything else blocks the run and nothing ships." width="640"></p>

</details>

Prefer clicking through it? The
[interactive mission-flow walkthrough](https://lembeschwifty.github.io/league-of-robots/#walkthrough)
on the deep-dive site lets you follow the path yourself.

Node colors, paired with labels: **blue = team work** · **amber = your decision** · **green = quality checks** · **teal = done** · **red =
blocked**. The diagram is a hand-drawn SVG (`docs/mission-flow.svg`), not Mermaid: full
screen-reader support (a `<title>` and a long `<desc>` inside the SVG, plus
the alt text above), computed-contrast colors (every text/fill pair is at
least 7:1), a transparent background that follows GitHub light and dark themes, and the
labels below so no meaning rests on color alone.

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

# Run the automated tests (147 of them; CI runs them on every push and PR)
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

A mission is a JSON file: `name`, `description`, the required
`interfaces` (`ui` and/or `cli`), and either a `stages` list or a
`profile` (never both); omit both for the default pipeline. Names are
validated up front, duplicate stages and unknown roles are rejected, and
every stage output is a strict JSON object. The full field list, a worked
example, the validation rules and the default-settings table are on
[the site's mission-spec section](https://lembeschwifty.github.io/league-of-robots/#spec).

## Customizing the team

Two optional mission-spec keys shape the team itself (ADR-014). `"roles"`
adds a specialist or re-prompts a built-in member, e.g.
`"roles": {"data-scientist": {"prompt": "You profile data and state assumptions."}}`;
the `owner` role is protected. `"extra_orders"` appends mission-specific
standing orders on top of the shared base ones, never replacing them.
Unknown roles fail at validation with a clean error, not mid-run. The full
rules, a worked example and the safety boundaries are on
[the site's customizing section](https://lembeschwifty.github.io/league-of-robots/#custom).

## Gate types

Four types: `always` (informational stages), `require_flag` (e.g.
`tests_passed`), `require_verdict` (e.g. `GO`), and `human` (your
typed `APPROVE`). A failed gate bounces findings back to the right stage
up to `max_iterations`, then blocks; a failed gate with no bounce target
blocks immediately. The full table, and the field-tested lesson on gate-flag
wording, are on
[the site's gates section](https://lembeschwifty.github.io/league-of-robots/#gates).

## Default pipeline (what runs when you omit `stages`)

Thirteen stages, architect through debrief, with your typed sign-off at the
interface, prototype and final gates; review and security run concurrently as
one audit round. The stage-by-stage table (roles, gates, bounce targets) and
the ADR notes behind the shape are on
[the site's pipeline section](https://lembeschwifty.github.io/league-of-robots/#pipeline).

## Going deeper

The full technical deep dive lives on the GitHub Pages site:
**<https://lembeschwifty.github.io/league-of-robots/>** — every adapter's
configuration (all 11 backends, streaming, capability negotiation), the
portable prompt packs, cost controls, the complete ADR record, all 147
tests per suite, and two complete demo runs you can reproduce offline
with zero keys: a happy-path build of a small CLI tool, and the same run
where a quality gate catches a failing test and bounces it back.

## Exit codes

`0` mission complete, `1` mission blocked (a gate failed, the retry
budget ran out, or sign-off was not given), `2` invalid mission spec. The
full table is on
[the site's exit-codes section](https://lembeschwifty.github.io/league-of-robots/#exits).

## Safety rules

`--auto-approve` skips interactive sign-off and is for CI and testing only.
Nothing is ever published, deployed, or released without the owner's explicit
approval.

## Repository map

- `docs/architecture.md` - component layout and the fourteen ADRs
- `docs/readme-standard.md` - the README standard every League-built project drafts its README with
- `docs/testing.md` - the complete testing and verification record: suites, verification history, live-run validation, CI, honest limits
- `docs/index.html` - the GitHub Pages deep dive: pipeline, adapters, prompt packs, cost controls, ADRs, tests, and the demo runs
- `docs/prompts.md` - the portable prompt packs: pack list and per-backend usage
- `prompts/` - the 20 shipped provider-agnostic role packs (cross-platform Phase 3, ADR-013)
- `.github/workflows/tests.yml` - CI: the full test suite on every push and pull request (Python 3.11/3.12/3.13)
- `docs/phases.md` - the League's mission phases, with the phase picture (`docs/phases-diagram.svg`, light and dark variants)
- `docs/session-log-2026-11-26.md` - the full record of the founding session
- `tools/make_git_repo.py` - stdlib fallback that hand-builds a valid `.git` object store where the git binary is unavailable

---

*Documentation owner: Robot 1-X, League of Robots. Last verified against
v0.6.0 + Unreleased (147 tests across 11 suites, counted per suite in the
source; test table, ADR list, default pipeline, cost controls, prompt
packs, CI and the testing record verified against the source on 2026-11-29;
lean pass applied the same day, and a detail pass the same day moved the mission-spec, gates, pipeline and exit-code detail to the deep-dive site — facts unchanged, wording and layout only).
Feedback: open an issue in this repository.*
