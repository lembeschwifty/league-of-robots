# Architecture

## Components

```
league_harness/
  agents.py    – role registry; every role's system prompt with standing orders embedded
  adapters.py  – LLM backends: MockAdapter (offline, deterministic) and MistralAdapter
  gates.py     – declarative gate rules: always / require_flag / require_verdict / human
  pipeline.py  – orchestrator: sequences stages, enforces gates, bounces failures
  state.py     – on-disk mission state: stages.json, decisions.md, challenges.md
  cli.py       – run / validate commands
```

## Flow

1. Load and validate the mission spec (fail fast on bad gates, duplicate stages, unknown roles).
2. For each stage in order: the adapter runs the stage's role with the mission context
   and all previous stage outputs.
3. The stage's gate is evaluated against the output:
   - pass → next stage
   - fail with `bounce_to` → re-run the target stage with the findings as feedback
   - fail without a bounce target → mission blocked
   - `human` gate → the pipeline pauses for explicit sign-off (APPROVE), by default interactively
4. Every stage output, decision and challenge round is written to the run folder.
5. The mission is `complete` only when every gate, including the human gate, passes.
   After sign-off, the debrief stage records the post-deployment review (ADR-007):
   mission end to end, issues found and solved, total cost to deploy, and
   recommendations for future features and improvements.

## ADRs

### ADR-001: Gates declarative in the mission spec, stages pluggable
- **Context**: The League's flow varies per mission (a CLI tool needs no UX stage; a docs-only mission needs no test stage).
- **Options**: hardcode the pipeline in Python; make it data-driven.
- **Decision**: the pipeline is data-driven; the spec can reorder, skip, or add stages; the orchestrator never changes per mission.
- **Consequences**: one validated engine, mission specs stay small and readable; the default pipeline covers the standard flow.

### ADR-002: JSON specs, stdlib only, state on disk
- **Context**: the build environment forbids package installs; the harness should be maximally portable.
- **Options**: YAML + PyYAML + pytest; JSON + stdlib unittest.
- **Decision**: JSON mission specs, zero third-party dependencies, run state as plain files (no database).
- **Consequences**: `pip install` nothing; a mission run is a folder anyone can read; slightly less friendly to hand-edit than YAML (acceptable for v1).

### ADR-003: Paced API adapter with backoff
- **Context**: the mission owner's standing preference — space out external API calls for large datasets or complex operations, learned from a real rate-limit failure on a bulk API task.
- **Options**: fire requests as fast as possible; pace every request and back off exponentially on 429/5xx.
- **Decision**: the Mistral adapter enforces a minimum interval between requests (default 1s) and retries 429/5xx and socket timeouts with exponential backoff, capped.
- **Consequences**: slower per stage but no quota walls; pacing is configurable via the adapter constructor.

### ADR-004: Lenient output parsing
- **Context**: LLMs sometimes wrap JSON in code fences or chatter; reasoning models return content as a list of typed parts (thinking/text).
- **Options**: hard-fail the stage; salvage with a fallback output.
- **Decision**: normalize content lists to text parts (discarding thinking blocks), strip fences, try to parse; on failure keep the raw text in `summary` with a finding instead of crashing the pipeline.
- **Consequences**: resilience at the cost of needing gates (not parse success) to decide quality.

### ADR-005: Generic `owner` role instead of a named person
- **Context**: the final-gate role was initially named after the harness's first owner.
- **Options**: keep the personal name; use a generic `owner` role whose identity is whoever runs the harness.
- **Decision**: the role registry exposes `owner` ("Mission Owner"); the default pipeline's final gate uses it, and all prompts/standing orders refer to "the mission owner".
- **Consequences**: the harness is reusable by anyone without editing prompts; the human sign-off gate is enforced the same way; a regression test pins the generic role.

### ADR-006: Hand-built git object store fallback
- **Context**: the build sandbox has no `git` binary and forbids package installs, but the project needs a real local repository.
- **Options**: skip version control until git is available; create the git object store by hand (zlib + SHA-1 from the Python stdlib).
- **Decision**: `tools/make_git_repo.py` writes blobs, trees, commit objects, `refs/heads/main`, HEAD and config directly — a standards-conformant repository.
- **Consequences**: the repo is immediately valid for any git client (clone, log, diff); the helper only creates the initial commit and refuses to run over an existing `.git`, so later work should use real git.

### ADR-007: UAT gate (Fry) and a post-sign-off debrief stage in the default pipeline
- **Context**: the mission owner added two steps to the League's process (2026-11-27): Fry, a user acceptance testing role that simulates standard and edge-case users with per-scenario verdicts, and a post-deployment debrief phase recording the mission review, issues found and solved, the total cost to deploy, and recommendations for future improvements.
- **Options**: leave both as opt-in stages in mission specs only; bake them into the default pipeline; model the debrief as an external process outside the run.
- **Decision**: the default pipeline gains a `uat` stage (role `uat`, `require_verdict` GO, `bounce_to` implementer) between `qa` and `release-prep`, and a `debrief` stage after the human gate (role `supervisor`, `always` gate, explicit debrief task) so the record lands in the run's paper trail.
- **Consequences**: the human gate is no longer the literal last stage, but it still gates the release itself: a blocked sign-off means no debrief; the debrief cannot block a mission (`always` gate); UAT failures bounce to the implementer like review and security; the pipeline shape regression test was updated to pin uat between qa and release-prep with the debrief last; mission specs can still reorder or skip both stages (ADR-001).

## Live-run findings (2026-11-26, mistral-small-latest)

1. **Reasoning models return structured content lists** (thinking + text parts). The
   adapter now normalizes them; thinking blocks are discarded so gates judge the answer.
2. **Gate-flag semantics must be explicit in stage tasks.** A planning-run tester
   honestly reported `tests_passed=false` (no tests executed yet), the gate bounced
   three times and blocked — correct gate behavior against an ambiguous spec. Fix:
   define what the flag means in the task text.
3. **Real agents produce real bounces:** the reviewer issued genuine NO-GOs twice in
   the completed run; both bounced to the implementer with findings before GO.
4. Socket read timeouts are retryable transient faults; the adapter now backs off
   instead of crashing.

### ADR-008: Cost controls — metering, profiles, model tiering, context trim, resume
- **Context**: the first post-deployment debrief (2026-11-27) could only estimate the mission's LLM cost because nothing metered token usage; the blocked live run wasted ~30–40% of API spend that a mock dry run would have caught; every mission defaulted to the full 10-role pipeline however small; stage prompts carried all previous outputs verbatim, so input tokens grew with pipeline length; and a blocked run had to be replayed from scratch. The mission owner approved the ranked cost-reduction backlog R1–R8.
- **Options**: keep estimating costs manually; add metering plus controls. For each control: meter in the adapter vs. in the pipeline; profiles as presets vs. docs-only guidance; trimming in the adapter vs. the orchestrator; resume by replaying vs. by seeding passed stages.
- **Decision**: (1) both adapters attach a `usage` block (`input_tokens`, `output_tokens`, `model`) to every stage output (mock reports zeros so the shape is uniform), and `stages.json` gains a `cost` block summed at finalize; (2) the spec gains `"profile": "lite"` (architect → implementer → test → review-with-security-checklist → qa-with-uat-and-release-checks → final gate → debrief) alongside the default `full` profile; (3) a stage (or the mission) may set `model`, passed to the adapter with `MISTRAL_MODEL` as fallback; (4) the orchestrator builds trimmed context — the most recent stage output verbatim, earlier stages as summary entries under a `context_budget` (default 4000 chars); (5) `--resume` seeds stages that already passed their gate from the prior run's `stages.json` and replays only from the first unfinished stage; human gates always re-ask.
- **Consequences**: debriefs report metered cost from data instead of estimates; small missions can run the lite bench; routine stages can route to cheaper models; long pipelines keep bounded input tokens; blocked missions resume without re-paying for passed stages. Resumed stages are marked `resumed` and excluded from the new-LLM-call count so cost accounting stays honest. Trimmed context trades detail for cost; the most recent output always travels in full, and the budget is per-mission configurable.
- **Process rules from the same backlog (not code)**: run every mission mock-first before any live run (R2); batch GitHub operations as single commits and verify by commit SHA plus targeted spot-checks instead of full byte read-backs (R6); keep the zero-infra posture, free-tier CI only (R8).

### ADR-009: Prototype-first gates — interface sign-off and prototype review before any build
- **Context**: the mission owner issued a standing order (2026-11-27): every future build asks the owner for sign-off on the target interfaces (UI / CLI / both) before any code is generated, and delivers a prototype for initial review before the full build. The harness is the League's pipeline, so the order is enforced mechanically, not left to prompt discipline.
- **Options**: encode it only in role prompts (cheap, but a chatty model could skip it); add the gates only to the default pipeline (the lite profile would escape); enforce in both profiles at spec level. A prototype-only prompt would let a live run drift; gates cannot be argued with.
- **Decision**: (1) the mission spec gains a required `interfaces` field: a non-empty, duplicate-free list of `ui` and/or `cli`, validated up front (specs without it are rejected cleanly by the CLI); (2) both the `full` and `lite` pipelines gain three stages after `architect`: `interface-signoff` (role `owner`, human gate), `prototype` (role `implementer`, producing a prototype appropriate to each declared interface: wireframe/mockup for UI, mock dry-run for CLI), and `prototype-review` (role `owner`, human gate releasing the full build); (3) human-gate prompts support a `{interfaces}` placeholder the orchestrator fills with the declared interfaces, so the owner signs off on what the mission actually targets; (4) the prototype-first order is added to the base standing orders embedded in every role's system prompt.
- **Consequences**: no mission reaches the implementer without two owner sign-offs (interfaces, prototype); a rejected sign-off blocks the run at that gate, and `--resume` replays from it (human gates are never carried over). The tradeoff is two more owner touchpoints and one more adapter call per run (a dry run costs 13 mock calls instead of 10 on the full profile); the cost is accepted because the standing order outranks speed. Existing specs break until they declare `interfaces` — deliberate, marked BREAKING in the changelog.
