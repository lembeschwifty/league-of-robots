# Architecture

## Components

```
league_harness/
  agents.py    – role registry; every role's system prompt with standing orders embedded
  model_ports.py – transport seam (ADR-010): the 11-adapter registry, per-family ports, pacing, backoff, streaming, usage metering
  adapters.py  – the shared StageAdapter: stage prompt, output contract, lenient JSON parsing over any registered port (incl. MockAdapter and MistralAdapter)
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


### ADR-010: ModelPort seam — one transport interface, 11 named adapters (cross-platform Phase 1)
- **Context**: the harness ran on exactly one live backend (Mistral) plus the mock. Adding a backend meant copying the whole adapter class: HTTP, auth, retries, prompt building, the JSON contract and metering duplicated per provider. The cross-platform roadmap (owner-approved 2026-11-27) targets frontier APIs, local open-source models and aggregators, with the owner designating explicit open-source routes (ollama, openclaw, qwen, deepseek, glm, kimi, generic openai-compat).
- **Options**: one adapter class per provider (copy-paste, N duplicated failure modes); a plugin/SDK abstraction (dependency, against the zero-dependency rule); or split provider-independent work from wire formats — a transport seam (`ModelPort.complete(system, user, model) -> (text, usage)`) plus one shared `StageAdapter`.
- **Decision**: split the adapter in two. `league_harness/model_ports.py` owns the seam: a registry of 11 named adapters (`mock`, `mistral`, `anthropic`, `google`, `ollama`, `openai-compat`, `openclaw`, `qwen`, `deepseek`, `glm`, `kimi`), per-family ports (OpenAI-compatible — covering mistral/openai-compat/openclaw/qwen/deepseek/glm/kimi — Anthropic Messages, Gemini generateContent, Ollama native /api/chat, mock), shared pacing (1s min interval), exponential backoff on 429/5xx, thinking-part normalization, and uniform usage metering. `adapters.StageAdapter` owns the stage prompt, the OUTPUT_CONTRACT, lenient JSON parsing and usage attachment, shared by every backend. Config is env-vars only (12-factor); localhost endpoints never require a key and use a 30s timeout instead of 240s so a silent local endpoint fails fast; every live adapter validates config at build time so a mission fails fast, not mid-pipeline. Ollama is a dedicated native-API adapter; OpenClaw talks to its gateway's OpenAI-compatible chat/completions surface (loopback-only, operator-equivalent — documented in the registry notes; no model required because the gateway routes to the configured agent); qwen/deepseek/glm/kimi are named presets over the OpenAI-compatible transport (thin config, not copy-pasted classes). `MistralAdapter` keeps its name, constructor and wire behavior for compatibility; it is the OpenAI-compatible transport pointed at the Mistral registry entry.
- **Consequences**: a new backend is one registry entry plus at most one port class; the prompt contract, metering, pacing and retry policy can never drift between providers. The cost is one more module and an indirection layer, accepted because the failure modes we standardize (retry, pacing, metering, strict-JSON hardening) are provider-independent while only the wire format varies. Phase 2 (capability negotiation, explicit degraded modes) plugs into the seam without touching the pipeline.

### ADR-011: Memory and latency — curated context, streaming transports, parallel audit group
- **Context**: long missions pay for context twice: every stage re-serialized prior outputs with `indent=2` JSON and a blind `[:8000]` slice that cut mid-structure and wasted roughly a third of the budget on whitespace; decisions/challenges rode in every prompt even though they are already recorded in the paper trail; `stages.json` was rewritten whole on every stage (quadratic disk writes as a run grows); and every stage was a blocking, non-streamed HTTP call, so a slow generation was indistinguishable from a hung backend until the 240s timeout, and a dead local endpoint burned 30s × retries before the first clear error. The mission owner approved the full nine-item backlog, including both design changes (streaming and concurrency).
- **Options**: trim at the prompt layer (adapter) or at the source (orchestrator curates, adapter renders); streaming everywhere vs. per-adapter opt-in; concurrency via ad-hoc parallel calls vs. a declarative `parallel_group` validated like gates.
- **Decision**: (1) the orchestrator curates context — recent output verbatim minus paper-trail fields (`decisions`, `challenges`, `usage`), older stages as summary entries under the existing `context_budget`, every string clamped (4000 chars) and list capped (10 items) *before* serialization; (2) the adapter serializes compactly (`separators=(",", ":")`), no indent, no blind slice; (3) verdict-only roles (reviewer, security, qa, uat, tester) get a shorter output contract (optional decisions/challenges/artifacts), cutting output tokens and latency; (4) every live port streams by default (`LEAGUE_STREAM=0` opts out): one shared SSE/NDJSON stream reader with per-family delta extractors, `LEAGUE_MAX_OUTPUT_CHARS` hard cap mid-stream, retries only while establishing the connection (an interrupted stream fails honestly rather than duplicating a generation); (5) local endpoints get a 2s pre-flight probe on the first call — connection-refused/timeout fail fast with a clear message, anything else counts as alive; (6) `record_stage` appends one compact JSON line to `stages.jsonl` (O(1) per stage); pretty `stages.json` is written at finalize, and resume falls back to the jsonl so a crashed run still resumes; (7) consecutive stages sharing `parallel_group` run concurrently via a thread pool — the default pipeline runs `review` + `security` as one `audit` group — with merged gate evaluation, one merged bounce feedback, one shared bounce target, and validation up front (no human gates in a group, no singleton groups, no divergent bounce targets, contiguous groups only); the shared Pacer is lock-guarded so concurrent calls still honor the 1s minimum interval globally.
- **Consequences**: input tokens on long pipelines drop (compact serialization plus paper-trail fields leaving the prompt); output tokens drop on verdict stages; the audit round costs one round trip instead of two; a hung or dead backend surfaces in seconds instead of minutes; the paper trail's quadratic rewrite is gone while keeping `stages.json` byte-compatible for readers. Honest costs: streaming changes wire behavior for every live backend (metering depends on providers emitting usage in stream chunks; backends that omit it report zeros — the non-streaming path remains available with `LEAGUE_STREAM=0`); concurrency merges two NO-GO feedbacks into one bounce (accepted: both reviewers see the same findings list); a malformed SSE chunk is skipped, not fatal. Tests pin both transport paths. Found during the build (Farnsworth watch): the pre-flight probe initially treated any connection reset as "dead" and tripped on servers that simply don't serve GET on `/` — the corrected semantics only count connection-refused and timeout as dead.

### ADR-012: Capability negotiation and explicit degraded modes (cross-platform Phase 2)
- **Context**: eleven adapters share one strict output contract, but backends differ wildly in JSON discipline and context size — a chatty local model answered prose around the JSON and silently failed verdict gates, and nothing in the run record said why. The roadmap (owner-approved 2026-11-27) scheduled Phase 2 as capability negotiation plus explicit degraded modes (JSON bounce-back, context chunking), plugging into the ADR-010 seam without touching the pipeline.
- **Options**: trust backends to self-describe via their APIs (fragile, inconsistent, and most small-model endpoints expose nothing); hard-code per-adapter limits (un-overridable); declare capabilities up front with env-overridable conservative estimates and record the negotiated record in the paper trail.
- **Decision**: (1) `model_ports.negotiate()` builds a capability record per adapter (`streaming`, `json: "prompt"` — the contract is enforced by prompt, no native JSON mode is assumed — `context_chars`, `max_output_chars`), validates it fail-fast at adapter build time, and it rides on the adapter; the pipeline writes it as the FIRST record of the paper trail (resume ignores records without `output`); `LEAGUE_CONTEXT_CHARS` overrides the budget, and a budget below the minimum viable prompt (4000 chars — contract plus boilerplate plus a floor of context) is rejected at negotiation, never trimmed into. (2) JSON bounce-back: an unparseable reply triggers ONE retry carrying the full original prompt plus the rejection and the raw reply; success marks `json_bounced`, a second failure keeps the lenient fallback marked `degraded: true`. Metering sums both attempts — a bounce-back is a real call, not a hidden one. (3) Context chunking: when the assembled prompt exceeds the negotiated budget, oversized entries (>2000 chars) are chunked once (head 1500 + honest marker + tail 1000); still-oversized chunked entries, or nothing chunkable remaining, drop oldest stages first; the stage output is marked `context_degraded: true` with a `context_actions` list recording exactly what the model did not see.
- **Consequences**: weak backends are usable rather than silently failing gates; every degraded stage is explainable from the run record alone (capabilities record + per-stage markers); the pipeline layer was untouched except for writing the negotiation record — the ADR-010 promise held. Honest costs: a bounced stage costs two LLM calls (metered); chunking trades context detail for fit, and a budget below the minimum is a hard error rather than a best-effort run. Found during the build: the prototype exposed that chunking can never fix a budget smaller than the fixed prompt furniture (contract + boilerplate) — hence the fail-fast minimum; and the first cut of the chunker re-chunked the same entry forever (a chunked entry stays above the chunk threshold), hanging the test suite — hence the chunk-once-then-drop rule, which the suite now pins.
