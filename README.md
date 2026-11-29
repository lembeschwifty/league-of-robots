# League of Robots — Agent Harness

<p align="center"><img src="docs/IMG_9736.webp" alt="League of Robots logo" width="320"></p>

**In one sentence:** this program organizes a team of AI assistants (each with a
specific job) to complete a task for you, checks their work at every step, and
never finishes anything without asking you for a final OK.

It was built for people who want AI to do more of the work, but want quality
checks and a human decision at the end, not just a one-shot answer.

---

## How it works

You describe a task in a small text file (a "mission"). The program then walks
that task through a team of specialists, one step at a time. Each step is a
different role, and between the steps are **quality gates**: checkpoints that
either pass the work along or send it back to be fixed.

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

The key idea: **if any check fails, the work goes back to be fixed, not
forward to be shipped.** And the release gate is always a person: you.

## What a run looks like

When you run a mission, you see a short status summary from every step, then
the program stops and waits for your approval:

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

After your sign-off, the debrief stage runs and files the post-deployment
record: what happened end to end, which issues were found and how they were
solved, the total cost to deploy, and recommendations for future features
and improvements.

If a quality gate catches a problem, the work is sent back and retried.
Click to see a real run where the tests failed once (the step order shows
the send-back):

<details>
<summary><strong>A real send-back: test failure caught by a gate</strong></summary>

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

You need Python 3.10 or newer on your computer (CI verifies 3.11/3.12/3.13;
3.10 is past end-of-life, so prefer 3.11+). That is the only requirement; there
is nothing to install.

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
# are reused, only the unfinished part re-runs; sign-off is always re-asked)
python -m league_harness.cli run mission.json --resume
```

During the run, the program pauses at the final gate. Type `APPROVE` to finish,
or anything else to stop. Nothing happens without that.

To use your own task: copy the example mission file, change `"description"` to
say what you want done, and run it.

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

Fry is the stand-in for real users: he walks end-to-end journeys as a
standard user and as edge-case users (first-timers, unusual input, empty
states, interruptions), and issues a pass / pass-with-concerns / fail verdict
per scenario. Tinny Tim verifies the code, Eddie verifies the features; Fry
verifies it works for humans.

## After each run: the paper trail

Every run writes a folder you can open and read:

- `stages.json` - what every step said and did, including retries, and the debrief
- `decisions.md` - the important choices made, with reasons
- `challenges.md` - where team members questioned each other's decisions

A run folder is named after the mission (so a mission called `my-mission`
writes to `runs/my-mission/` by default, or wherever `--out` points):

```text
runs/my-mission/
  stages.json      every stage output, with attempts and gate results
  decisions.md     ADR-style entries: context, options, decision, consequences
  challenges.md    peer-review rounds: question, answer, outcome
```

The last recorded stage of a completed run is the debrief: the post-deployment
record of the mission end to end, the issues found and how they were solved,
the total cost to deploy, and recommendations for future features and
improvements. It only runs after your sign-off: a blocked release has no debrief.

## Connecting real AI (optional)

Offline demo mode is the default and needs nothing. To have a real Mistral AI
model do the thinking instead:

```bash
export MISTRAL_API_KEY=your-key-here        # from console.mistral.ai
python -m league_harness.cli run examples/missions/example-mission.json --adapter mistral
```

The program deliberately spaces out its API calls and waits politely when the
service asks it to slow down. Optional settings: `MISTRAL_MODEL` (which model
to use) and `MISTRAL_BASE_URL`.

---

# Technical reference

Details for developers, below the plain-language part.

## Mission spec format

A mission is a JSON file: `name`, `description`, and the required
`interfaces` (a list of `ui` and/or `cli`: what this build targets — the
interface sign-off gate presents it), plus optional `max_iterations`
(default 3), optional `adapter` (any of the 11 registered names — see
[Adapters](#adapters)), optional `simulate_failures` (mock adapter testing),
optional `profile` (`full`, the default, or `lite`), and either optional
`stages` or a `profile` (never both). Omit `stages` and `profile` to use the default
pipeline shown in the diagram above.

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
unknown roles are rejected up front.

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
blocks. This was learned in a live run and is baked into the example spec.

## Stage output contract

Adapters return a JSON object with `summary`, `verdict`, `passed`,
`tests_passed`, `findings`, `decisions`, `challenges`, and `artifacts`.
Decisions are recorded ADR-style (context, options, decision, consequences);
challenges record peer-review rounds (question, answer, outcome).

## Adapters

Two layers (ADR-010): a transport seam (`league_harness/model_ports.py`,
one `ModelPort` per wire-format family) and a shared `StageAdapter` that
builds the stage prompt, enforces the strict JSON output contract and meters
usage for every backend. Config is environment variables only — never paste
keys into mission specs or chat. Localhost endpoints never require a key,
and every live adapter validates its env config when the run starts, failing
fast with a clear message. All ports share the same pacing (1s minimum
interval) and exponential backoff on 429/5xx, and all meter token usage. Click to
expand the full adapter list:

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

Reasoning-model content lists (thinking/text parts) are normalized to plain
text for every OpenAI-style backend, discarding thinking blocks so gates
judge the answer, not the scratchpad.

**Streaming and latency controls (ADR-011):** every live port streams by
default (`stream: true`), so long generations are observable and a hung
backend is visible immediately instead of after a 240s timeout. Set
`LEAGUE_STREAM=0` to use the non-streaming path. `LEAGUE_MAX_OUTPUT_CHARS`
(default 100000) caps a single stage's generated text. Local endpoints get
a 2s pre-flight probe before the first call: a dead local server fails in
seconds with a clear message. Consecutive stages sharing a
`"parallel_group"` run concurrently (the default pipeline runs `review`
and `security` as one `audit` group), with their gates merged and one
shared bounce target.

**Capability negotiation and degraded modes (ADR-012):** every adapter is
negotiated before the first stage (streaming, JSON mode, context and
output limits) and the negotiated record is the first entry in the run's
paper trail. `LEAGUE_CONTEXT_CHARS` (default 60000) overrides the context
budget; budgets below the 4000-char minimum viable prompt are rejected
fail-fast. A reply that fails JSON parsing gets one bounce-back retry —
the full original prompt plus the rejection — before the stage is marked
`degraded`. A prompt that exceeds the negotiated budget degrades
explicitly: oversized entries are chunked once with honest markers, older
stages drop only after, and the stage output records `context_degraded`
with the exact actions taken.

Example: run a mission on a local Ollama model.

```bash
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
`export-prompts` subcommand exports them as provider-agnostic
`prompts/<role>.md` packs (ADR-013) that you can feed as system prompts to
any chat-completions endpoint — frontier APIs, local models or aggregators:

```bash
# check-only (default): report drift, write nothing, exit 1 on drift
python -m league_harness.cli export-prompts --skills-dir <skills> --out prompts

# write: refresh only changed packs, remove packs whose skill disappeared
python -m league_harness.cli export-prompts --skills-dir <skills> --out prompts --write
```

The export is **diff-gated**: an unchanged pack is never touched (its mtime
is preserved), and the check-only mode writes nothing and exits 1 when the
committed packs lag the skills, so CI can enforce pack freshness. Each pack
is transformed for use outside the Vibe runtime: wrapper lines are stripped,
the frontmatter is normalized to single-line `name:` / `description:` keys,
and a provenance header points back to the canonical skill.

**De-personalization is runtime configuration only:** the forbidden name
pattern comes from the `OWNER_NAME` env var or `--pattern`, never from the
repo, and an unconfigured run prints a visible `SKIPPED` line instead of
silently passing — the same contract as the shipping-rules CI check.

The repo ships the first export snapshot of all 17 packs; full documentation
is in [docs/prompts.md](docs/prompts.md). Click to expand the pack list:

<details>
<summary><strong>The 17 shipped packs</strong></summary>

- `league-supervisor-bender` — supervisor: runs the show, delegates, reports
- `league-architect-borax` — system design and planning
- `league-implementer-clamps` — builds the work
- `league-tester-tinny-tim` — verification and tests
- `league-reviewer-robot-santa` — code review
- `league-security-url` — security audit
- `league-qa-eddie` — feature-level QA verdict
- `league-uat-fry` — user acceptance testing
- `league-devops-flexo` — builds, CI/CD, environments, packaging
- `league-ux-calculon` — UX/UI design and review
- `league-techwriter-robot-1-x` — technical documentation
- `league-watchdog-farnsworth` — build-phase watchdog
- `league-blind-joe` — hallucination and gibberish detection
- `league-don-bot` — bloat reduction and output integrity
- `league-underboss-joey` — veto authority over Don Bot decisions
- `league-devil-robot-devil` — adversarial devil's advocate
- `league-investigate` — quick-fire investigation dispatch

</details>

## Adding a role

The role registry is a plain dict in `league_harness/agents.py`. To add a
specialist, add an entry with a name and system prompt; standing orders are
appended automatically:

```python
ROLES["data-scientist"] = {
    "name": "Hedonism Bot",
    "prompt": "You are the League's data analyst. Frame everything as an "
              "experiment. Report metrics with confidence, not vibes.",
}
```

The role is immediately usable as any stage's `"role"` in a mission spec;
unknown roles are rejected up front by mission validation, so a typo fails
fast instead of silently doing nothing.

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

Stages 7 and 8 (review and security) share `parallel_group: "audit"` and run
**concurrently** (ADR-011): one round trip instead of two, gates merged, one
shared bounce target. Everything else is sequential.

Stages 2-4 are the prototype-first gates (ADR-009), from the mission
owner's standing order: before any build code is generated, you sign off on
the declared target interfaces (UI / CLI / both, from the mission's required
`interfaces` field), and you review a prototype before the full build
starts. Rejected sign-offs block the run at that gate; `--resume` replays
from it.

The debrief stage carries an explicit task: end-to-end mission review, issues
found and how they were solved, total cost to deploy the app, and
recommendations for future features and improvements. It runs only after the
human gate passes and can never block the mission (see ADR-007).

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

## Standing orders (built into every role)

Every role's system prompt embeds these non-negotiable rules, so any adapter
inherits them:

- Quality over speed: no cutting corners, no skipped verification, no
  deferred known issues.
- No cutting corners: do it the proper way; if that is genuinely impossible,
  say so and get the owner's approval for any workaround, never a hidden one.
- Best over fastest: "fast but worse" requires the mission owner's explicit
  approval.
- Decision scrutiny: significant decisions state rationale and withstand
  peer challenge; authority ("because I decided") is not an answer.
- Nothing is published, deployed, or released without the mission owner's
  explicit final sign-off.
- Prototype-first with interface sign-off: before any production code is
  generated, the owner signs off on the target interfaces (UI / CLI /
  both), and a prototype is delivered for the owner's initial review
  before the full build. No interface sign-off, no code; no prototype
  review, no full build (see ADR-009).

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

## Cost controls (v0.3)

The first post-deployment debrief could only *estimate* what a mission cost.
v0.3 closes that gap and adds controls so the next debrief reports measured,
smaller numbers:

- **Metering:** every stage output carries a `usage` block (`input_tokens`,
  `output_tokens`, `model`); `stages.json` ends with a summed `cost` block,
  and the CLI prints `cost: N LLM calls, X input tokens, Y output tokens`
  at the end of every run. The debrief reads it from data, not estimates.
- **Lite profile:** `"profile": "lite"` runs a 10-stage bench for small
  missions — review absorbs the security checklist, QA absorbs UAT and
  release checks — every quality verdict still gates before your sign-off.
- **Model tiering:** a stage (or the whole mission) can set `"model"`, so
  routine stages can run on a cheap model and judgment stages on a strong
  one. `MISTRAL_MODEL` stays the fallback.
- **Context trimming:** only the most recent stage output travels verbatim;
  earlier stages travel as summaries within a `context_budget` (default
  4000 chars). Input tokens no longer grow with pipeline length.
- **Resume:** `--resume` reuses stages that already passed their gate in the
  same run folder and replays only from the first unfinished stage. Resumed
  stages are marked `resumed` and don't count as new LLM calls. Your
  sign-off is never carried over: the final gate always re-asks.

Two process rules from the same review are standing practice, not code:
run every mission mock-first before any live run, and batch repository
operations (single-commit pushes, verification by commit SHA plus targeted
spot-checks).

## Test suite

Run everything with `python -m unittest discover -s tests` (130 tests across
10 suites; CI runs them on every push and pull request). The full testing
and verification record (per-suite detail, verification history by
version, live-run validation, CI, and honest limits) is in
[docs/testing.md](docs/testing.md). Click to expand:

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

## Exit codes

| Code | Meaning |
|---|---|
| 0 | mission complete (every gate passed, including your sign-off, and the debrief was recorded) |
| 1 | mission blocked: a gate failed without a bounce target, `max_iterations` was exceeded, or sign-off was not given |
| 2 | invalid mission spec: the mission file failed validation (bad gates, duplicate stages, unknown roles, missing `interfaces`); the CLI prints a clean error instead of a traceback |

## Architecture and history

- `docs/architecture.md` - component layout and the thirteen ADRs
- `docs/readme-standard.md` - the README standard every League-built project drafts its README with
- `docs/testing.md` - the complete testing and verification record: suites, verification history, live-run validation, CI, honest limits
- `docs/prompts.md` - the portable prompt packs: pack list and per-backend usage
- `prompts/` - the 17 shipped provider-agnostic role packs (cross-platform Phase 3, ADR-013)
- `.github/workflows/tests.yml` - CI: the full test suite on every push and pull request (Python 3.11/3.12/3.13)
- `docs/phases.md` - the League's mission phases, with the phase picture (`docs/phases-diagram.svg`, light and dark variants)
- `docs/session-log-2026-11-26.md` - the full record of the founding session
- `tools/make_git_repo.py` - stdlib fallback that hand-builds a valid `.git`
  object store where the git binary is unavailable

## Safety rules

`--auto-approve` skips interactive sign-off and is for CI and testing only.
Nothing is ever published, deployed, or released without the owner's explicit
approval.

---

*Documentation owner: Robot 1-X, League of Robots. Last verified against
v0.6.0 + Unreleased (130 tests across 10 suites, counted per suite in the
source; the test table, ADR list, default pipeline, cost controls, prompt
packs, CI and the testing record verified against the source on 2026-11-29).
Feedback: open an issue in this repository.*
