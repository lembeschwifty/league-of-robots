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
flowchart TD
    A["Your mission<br/>(a small text file)"] --> B["1. Architect<br/>plans the work"]
    B --> C["2. Implementer<br/>builds it"]
    C --> D{"3. Tests<br/>pass?"}
    D -- "no" --> C
    D -- "yes" --> E{"4. Code review<br/>approves?"}
    E -- "no" --> C
    E -- "yes" --> F{"5. Security check<br/>clean?"}
    F -- "no" --> C
    F -- "yes" --> G{"6. Final quality<br/>check OK?"}
    G -- "no" --> B
    G -- "yes" --> GA{"7. User acceptance<br/>testing passes?"}
    GA -- "no" --> C
    GA -- "yes" --> H["8. Release prep<br/>(nothing is deployed)"]
    H --> I{{"9. YOUR APPROVAL<br/>required, typed by you"}}
    I -- "you type APPROVE" --> J["Done"]
    I -- "anything else" --> K["Blocked<br/>(nothing ships)"]
    J --> L["10. Post-deployment<br/>debrief (recorded)"]
```

**If any check fails, the work goes back to be fixed, not forward to be
shipped — and the release gate is always a person: you.**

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

---

# Technical reference

Details for developers, below the plain-language part — ordered by task:
define a mission, understand the pipeline and its exits, pick a backend,
export portable prompts, control cost, extend the team, then the
guarantees (standing orders, ADRs) and the verification record.
Everything reference-heavy is collapsible.
## Mission spec format

A mission is a JSON file: `name`, `description`, and the required
`interfaces` (a list of `ui` and/or `cli`: what this build targets — the
interface sign-off gate presents it), plus optional `max_iterations`
(default 3), `adapter` (any of the 11 registered names — see
[Adapters](#adapters)), `simulate_failures` (mock adapter testing),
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

## Exit codes

| Code | Meaning |
|---|---|
| 0 | mission complete (every gate passed, including your sign-off, and the debrief was recorded) |
| 1 | mission blocked: a gate failed without a bounce target, `max_iterations` was exceeded, or sign-off was not given |
| 2 | invalid mission spec: the mission file failed validation (bad gates, duplicate stages, unknown roles, missing `interfaces`); the CLI prints a clean error instead of a traceback |

## Adapters

Two layers (ADR-010): a transport seam (`league_harness/model_ports.py`, one
`ModelPort` per wire-format family) and a shared `StageAdapter` that builds
the stage prompt, enforces the strict JSON output contract and meters usage
for every backend. Config is environment variables only — never paste keys
into mission specs or chat. Localhost endpoints never require a key, every
live adapter validates its env config when the run starts (fail fast with a
clear message), all ports share the same pacing (1s minimum interval) and
exponential backoff on 429/5xx, and all meter token usage. Reasoning-model
thinking blocks are normalized away so gates judge the answer, not the
scratchpad.

<details>
<summary><strong>The 11 adapters and their configuration</strong></summary>

- `mock` (default): deterministic, offline, zero keys; `simulate_failures`
  injects gate failures to test routing. Suitable for CI.
- `mistral`: calls api.mistral.ai. Config: `MISTRAL_API_KEY` (required),
  `MISTRAL_MODEL` (default `mistral-large-latest`), `MISTRAL_BASE_URL`.
- `anthropic`: Anthropic Messages API. Config: `ANTHROPIC_API_KEY`,
  `ANTHROPIC_MODEL` (default `claude-sonnet-4-5`), `ANTHROPIC_BASE_URL`.
- `google`: Gemini generateContent. Config: `GEMINI_API_KEY`,
  `GOOGLE_MODEL` (default `gemini-2.5-flash`), `GOOGLE_BASE_URL`.
- `ollama` (**open-source / local**): Ollama's native `/api/chat`, localhost
  by default, no key. Config: `OLLAMA_URL`, `OLLAMA_MODEL` (set the model
  you pulled).
- `openai-compat` (**open-source / local**): any OpenAI-compatible endpoint
  — vLLM, llama.cpp, LM Studio, OpenRouter. Config: `OPENAI_BASE_URL`
  (required), `OPENAI_MODEL`, `OPENAI_API_KEY` (only when the endpoint is
  remote).
- `openclaw` (**open-source / local**): an OpenClaw Gateway's
  OpenAI-compatible chat/completions endpoint. Enable
  `gateway.http.endpoints.chatCompletions` in your OpenClaw config; the
  endpoint is operator-equivalent, so keep it loopback-only. No model is
  needed — the gateway routes to your configured agent. Config:
  `OPENCLAW_URL`, `OPENCLAW_TOKEN` (when gateway auth is on).
- `qwen` (**open-source model**): Qwen via DashScope's OpenAI-compatible
  endpoint. Config: `QWEN_API_KEY`, `QWEN_MODEL` (default `qwen-max`).
- `deepseek` (**open-source model**): DeepSeek's OpenAI-compatible API.
  Config: `DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL` (default `deepseek-chat`).
- `glm` (**open-source model**): GLM (Z.ai / Zhipu). Config: `GLM_API_KEY`,
  `GLM_MODEL` (default `glm-5.3-flash`).
- `kimi` (**open-source model**): Kimi K3 (Moonshot). Config: `KIMI_API_KEY`,
  `KIMI_MODEL` (default `kimi-k3`).

</details>

**Streaming and latency controls (ADR-011):** every live port streams by
default (`LEAGUE_STREAM=0` opts out); `LEAGUE_MAX_OUTPUT_CHARS` (default
100000) caps a stage's generated text; local endpoints get a 2s pre-flight
probe so a dead local server fails in seconds; consecutive stages sharing a
`"parallel_group"` run concurrently (the default pipeline runs `review` and
`security` as one `audit` group) with merged gates and one shared bounce
target.

**Capability negotiation and degraded modes (ADR-012):** every adapter is
negotiated before the first stage (streaming, JSON mode, context and output
limits); the negotiated record is the first entry in the run's paper trail.
`LEAGUE_CONTEXT_CHARS` (default 60000) overrides the context budget, with a
4000-char minimum viable prompt enforced fail-fast. A reply that fails JSON
parsing gets one bounce-back retry — the full original prompt plus the
rejection — before the stage is marked `degraded`. An oversized prompt
degrades explicitly: entries are chunked once with honest markers, older
stages drop only after, and the output records `context_degraded` with the
exact actions taken.

```bash
# Example: run a mission on a local Ollama model
OLLAMA_MODEL=qwen3:14b python -m league_harness.cli run mission.json --adapter ollama
```

**Honest limits:**

- The mock adapter exercises the pipeline, gates and paper trail, but its
  stage outputs are placeholders: it does not design, build or judge
  anything. Real work needs the mistral adapter.
- If the adapter itself fails (bad key, network down after retries), the
  stage is not crashed: the output is recorded as a NO-GO with the error as
  a finding, so gates bounce or block on real information.

## Portable prompt packs (cross-platform Phase 3)

The League role skills live as Vibe skills and stay **canonical** there. The
`export-prompts` subcommand (ADR-013) exports them as provider-agnostic
`prompts/<role>.md` packs you can feed as system prompts to any
chat-completions endpoint — frontier APIs, local models or aggregators:

```bash
# check-only (default): report drift, write nothing, exit 1 on drift
python -m league_harness.cli export-prompts --skills-dir <skills> --out prompts

# write: refresh only changed packs, remove packs whose skill disappeared
python -m league_harness.cli export-prompts --skills-dir <skills> --out prompts --write
```

The export is **diff-gated**: unchanged packs are never touched (mtime
preserved), and check-only mode exits 1 when committed packs lag the skills,
so CI can enforce freshness. Each pack is transformed for use outside the
Vibe runtime (wrapper lines stripped, frontmatter normalized, provenance
header pointing back to the canonical skill). **De-personalization is runtime
configuration only:** the forbidden name pattern comes from the `OWNER_NAME`
env var or `--pattern`, never from the repo; an unconfigured run prints a
visible `SKIPPED` line instead of silently passing. The repo ships the first
export snapshot of all 18 packs; full documentation is in
[docs/prompts.md](docs/prompts.md).

<details>
<summary><strong>The 18 shipped packs</strong></summary>

`league-supervisor-bender`, `league-architect-borax`,
`league-implementer-clamps`, `league-tester-tinny-tim`,
`league-reviewer-robot-santa`, `league-security-url`, `league-qa-eddie`,
`league-uat-fry`, `league-devops-flexo`, `league-ux-calculon`,
`league-techwriter-robot-1-x`, `league-watchdog-farnsworth`,
`league-blind-joe`, `league-don-bot`, `league-underboss-joey`,
`league-devil-robot-devil`, `league-investigate`, `league-preacherbot`

</details>

## Cost controls (v0.3)

The first post-deployment debrief could only *estimate* what a mission cost;
v0.3 closed that gap so the next debrief reports measured, smaller numbers:

- **Metering:** every stage output carries a `usage` block;
  `stages.json` ends with a summed `cost` block, and the CLI prints
  `cost: N LLM calls, X input tokens, Y output tokens` after every run.
  The debrief reads it from data, not estimates.
- **Lite profile:** `"profile": "lite"` runs a 10-stage bench for small
  missions (review absorbs the security checklist, QA absorbs UAT and
  release checks); every quality verdict still gates before your sign-off.
- **Model tiering:** a stage (or the whole mission) can set `"model"`, so
  routine stages run on a cheap model and judgment stages on a strong one.
  `MISTRAL_MODEL` stays the fallback.
- **Context trimming:** only the most recent stage output travels verbatim;
  earlier stages travel as summaries within a `context_budget` (default
  4000 chars), so input tokens no longer grow with pipeline length.
- **Resume:** `--resume` reuses stages that already passed their gate and
  replays from the first unfinished stage; resumed stages don't count as
  new LLM calls, and your sign-off is never carried over — the final gate
  always re-asks.

Two process rules from the same review are standing practice, not code: run
every mission mock-first before any live run, and batch repository
operations (single-commit pushes, verification by commit SHA plus targeted
spot-checks).

## Adding a role

The role registry is a plain dict in `league_harness/agents.py`. Add an
entry with a name and system prompt; standing orders are appended
automatically, and the role is immediately usable as any stage's `"role"`
(a typo fails fast: unknown roles are rejected up front by validation):

```python
ROLES["data-scientist"] = {
    "name": "Hedonism Bot",
    "prompt": "You are the League's data analyst. Frame everything as an "
              "experiment. Report metrics with confidence, not vibes.",
}
```

## Standing orders (built into every role)

Every role's system prompt embeds these non-negotiable rules, so any adapter
inherits them: quality over speed; no cutting corners (any workaround is
explicit and owner-approved, never hidden); "fast but worse" needs the
mission owner's explicit approval; significant decisions state rationale and
withstand peer challenge; nothing is published, deployed or released without
the owner's explicit final sign-off; prototype-first with interface
sign-off (no interface sign-off, no code; no prototype review, no full
build — see ADR-009); and peer calling: members may call on each other
directly for help with the current mission without waiting for the
owner's input — the caller stays accountable for the outcome, and the
final gate is untouched.

## Decision record (ADRs)

The short version; full context, options and consequences in
`docs/architecture.md`. Click to expand:

<details>
<summary><strong>ADR-001 through ADR-013</strong></summary>

| ADR | Decision |
|---|---|
| ADR-001 | Gates are declarative in the mission spec; stages are pluggable, the orchestrator never changes per mission |
| ADR-002 | JSON specs, stdlib only, run state as plain files on disk (no database, no installs) |
| ADR-003 | The Mistral adapter paces requests (1s minimum) and retries 429/5xx with exponential backoff |
| ADR-004 | Lenient output parsing: strip code fences, normalize content lists, salvage with findings instead of crashing |
| ADR-005 | The final-gate role is the generic `owner`, never a named person |
| ADR-006 | `tools/make_git_repo.py` hand-builds a valid `.git` object store where the git binary is unavailable |
| ADR-007 | The default pipeline gains a UAT gate (Fry) between QA and release prep, and an always-pass debrief stage after the human gate |
| ADR-008 | Cost controls: metered token usage per stage and a summed `cost` block; a `lite` profile; per-stage `model` tiering; trimmed stage context under a `context_budget`; `--resume` from the last passed gate |
| ADR-009 | Prototype-first gates: a required `interfaces` field, plus `interface-signoff` and `prototype-review` owner gates around a `prototype` stage before the implementer, in both profiles |
| ADR-010 | ModelPort seam: one transport interface with 11 named adapters (cross-platform Phase 1) |
| ADR-011 | Memory and latency: curated context, streaming transports, parallel audit group |
| ADR-012 | Capability negotiation before the first stage, with explicit degraded modes (JSON bounce-back, context chunking) |
| ADR-013 | Diff-gated prompt export: portable role packs with runtime-config de-personalization (cross-platform Phase 3) |

</details>

## Test suite

Run everything with `python -m unittest discover -s tests` (130 tests across
10 suites; CI runs them on every push and pull request). The full testing
and verification record is in [docs/testing.md](docs/testing.md). Click to
expand:

<details>
<summary><strong>All 10 suites, 130 tests</strong></summary>

| File | Tests | What it verifies |
|---|---|---|
| `tests/test_gates.py` | 8 | each gate type passes/fails correctly; bad gate configs (unknown types, missing prompts, non-existent `bounce_to`) are rejected |
| `tests/test_pipeline.py` | 16 | clean runs complete; state files are written; gate failures bounce back and recover; persistent failures block at `max_iterations`; human gate blocks without sign-off and passes with it; mission specs are validated (duplicate stages, path traversal in names); `--adapter` never writes files next to the spec; the default pipeline shape (UAT between QA and release prep, human gate before the debrief, debrief last); the UAT gate bounces to the implementer and recovers; Fry's role is registered; the debrief only runs after sign-off and is recorded; the default pipeline ends with the generic `owner` role at the human gate |
| `tests/test_cli_eof.py` | 1 | regression: closed stdin at the human gate blocks with exit code 1 and a clear message, no traceback (found in a live run) |
| `tests/test_cost_controls.py` | 16 | metering: every stage output carries `usage` and `stages.json` ends with a summed `cost` block; profiles: `lite` resolves and runs, unknown profiles and `stages`+`profile` together are rejected; context trimming: recent output verbatim, older stages summarized under the budget, tight budgets drop older stages; resume: passed stages are reused and don't count as new calls, fresh dirs start from scratch, the human gate always re-asks; model tiering: stage and mission `model` reach the adapter |
| `tests/test_model_ports.py` | 22 | the 11-adapter registry, open-source/local designations, fail-fast config validation, every wire format's request shape/auth/usage against a local stub server, retry-on-429, content normalization, lenient JSON parsing, CLI adapter routing |
| `tests/test_prototype_gates.py` | 13 | the interface-signoff and prototype-review gates: required `interfaces` field, rejection of bad specs, gate order, prompt `{interfaces}` filling |
| `tests/test_memory_speed.py` | 15 | streaming (SSE and NDJSON) assembles text and usage; the output cap stops reading; the local pre-flight fails fast on a dead endpoint; parallel groups run concurrently with merged gate failures and config validation (no human gates, no singleton groups, one bounce target); curated context drops paper-trail fields and clamps strings/lists; compact prompt serialization; the verdict-role contract; incremental `stages.jsonl` with resume fallback |
| `tests/test_check_shipping_rules.py` | 10 | the shipping-rules CI check: throwaway git repositories run the script exactly as CI does, covering the changelog rule, the de-personalization pattern from runtime configuration, and the first-push skip |
| `tests/test_capabilities.py` | 12 | capability negotiation (ADR-012): the negotiated record, the `LEAGUE_CONTEXT_CHARS` budget override and minimum, the JSON bounce-back retry before a `degraded` mark, and explicit context degradation |
| `tests/test_prompt_export.py` | 17 | the prompt export (ADR-013): the transform and provenance header, diff gating (check-only exits 1 on drift, `--write` touches only changed packs and removes stale ones), runtime-only de-personalization with a visible SKIP, and the CLI subcommand |

</details>

## Safety rules

`--auto-approve` skips interactive sign-off and is for CI and testing only.
Nothing is ever published, deployed, or released without the owner's explicit
approval.

## Repository map

- `docs/architecture.md` - component layout and the thirteen ADRs
- `docs/readme-standard.md` - the README standard every League-built project drafts its README with
- `docs/testing.md` - the complete testing and verification record: suites, verification history, live-run validation, CI, honest limits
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
