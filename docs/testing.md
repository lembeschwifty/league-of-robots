# Testing and verification

This page is the complete record of how the harness itself is tested and
verified: the automated suites, the live-run validation, the CI, and the
honest limits of each. The GitHub Pages site carries the short test table;
this page carries the detail and the history.

Diataxis job of this page: **reference + explanation** (what is tested, and
why it is tested that way). It travels with the code and is reviewed like
code.

## How to run the tests

```bash
python -m unittest discover -s tests        # all 376 tests, offline, no keys
python -m unittest tests.test_gates -v      # a single suite, verbose
```

Nothing here needs an API key or a network connection: unit and integration
tests run against the deterministic mock adapter or a local stub HTTP
server, so the full suite runs in CI and on a plane.

## The test suites (376 tests, all passing)

The suite is pure standard-library `unittest` (ADR-002): zero dependencies,
nothing to install, deterministic. Each file targets one layer of the
harness. Click to expand the full table:

<details>
<summary><strong>All 17 suites, 376 tests</strong></summary>

| File | Tests | Layer | What it verifies |
|---|---|---|---|
| `tests/test_gates.py` | 8 | gates | Every gate type passes and fails correctly: `always` passes unconditionally; `require_verdict` is case-insensitive on `GO` and fails on `NO-GO` or a missing verdict; `require_flag` checks the named boolean; a `human` gate without a prompt is a config error. Bad configs are rejected up front: unknown gate types, and `bounce_to` targets that do not exist as stages. |
| `tests/test_pipeline.py` | 16 | orchestrator | Clean runs complete and write the paper trail (`stages.json`, `decisions.md`, `challenges.md`); a gate failure bounces to its target and recovers; persistent failures block at `max_iterations` instead of shipping; human gates block without sign-off (now at `interface-signoff`, the first owner gate) and pass with it; mission specs are validated (missing fields, duplicate stage names, unknown roles, path traversal in mission names); the CLI `--adapter` override never writes files next to the mission spec (regression); the default pipeline shape is pinned: UAT between QA and release-prep, human gate before the debrief, debrief last, UAT NO-GO bounces to the implementer and recovers, Fry's role registered, the final-gate role is the generic `owner`. |
| `tests/test_cli_eof.py` | 1 | CLI (subprocess) | Regression from a live run: closed stdin at the human gate (scripted/CI runs) must block with exit code 1 and a clear message, never an EOFError traceback. Runs the real CLI as a subprocess with stdin closed. |
| `tests/test_cost_controls.py` | 16 | cost controls (ADR-008) | Metering: every stage output carries a `usage` block and `stages.json` ends with a summed `cost` block. Profiles: `lite` resolves and runs; unknown profiles and `stages`+`profile` together are rejected. Context trimming: the most recent output travels verbatim, older stages are summarized under the `context_budget`, tight budgets drop the oldest stages first. Resume: passed stages are reused and excluded from the new-call count, fresh directories start from scratch, the human gate always re-asks. Model tiering: stage- and mission-level `model` reach the adapter. |
| `tests/test_model_ports.py` | 44 | transport seam (ADR-010) | The 18-adapter registry and its open-source/local designations; fail-fast env config validation at build time; every wire format's request shape, auth and usage parsing exercised against a local stub HTTP server (no network); retry-on-429 with backoff; reasoning-model content normalization; lenient JSON parsing; CLI `--adapter` routing for all 11 names. |
| `tests/test_prototype_gates.py` | 13 | prototype-first gates (ADR-009) | The required `interfaces` field and its validation (missing, empty, duplicates, bad values rejected); gate order in both profiles; both owner gates block without approval; the `{interfaces}` prompt placeholder is filled from the spec; the example specs are valid. |
| `tests/test_memory_speed.py` | 17 | memory & latency (ADR-011) | Streaming: SSE and NDJSON transports assemble text and usage; the output cap (`LEAGUE_MAX_OUTPUT_CHARS`) stops reading mid-stream; the 2s local pre-flight probe fails fast on a dead endpoint. Parallel groups: `parallel_group` stages run concurrently with merged gate failures and shared bounce target, with up-front validation (no human gates in a group, no singletons, one bounce target). Curated context: paper-trail fields are dropped, strings clamped, lists capped, compact prompt serialization. The shorter verdict-role output contract. Incremental `stages.jsonl` paper trail with resume fallback to the jsonl. |
| `tests/test_handoffs.py` | 33 | handoffs and prompts (ADR-016) | Builder and checkers see the full design and build; a failed gate replays every step between the fix and the check; failures are capped per run; resume ignores a pass on an older build; the goal reaches every stage; full packs load, short mode and the missing-pack fallback work. |
| `tests/test_real_test_runs.py` | 25 | real test runs (ADR-018) | A real failure overrules the tester's prediction and reaches the builder; a test file cannot replace the build; unsafe paths are left out; a broken sandbox is reported, not blamed on the code; the same checks run in SandCastle and in a container: no network, a read-only system, the owner's files out of reach, endless code stopped |
| `tests/test_design_panel.py` | 32 | design panel (ADR-020) | Reviewers read the draft independently and at the same time; the author answers their findings; a failed reviewer or revision never loses the draft and is shown at sign-off with the reason; a backup takes over when a reviewer or the robots' own model has no credit (ADR-021); every step is recorded and counted once; a missing key stops the run before the first call |
| `tests/test_team_chat.py` | 74 | team chat (ADR-022) | A question gets an answer from the right teammate, within the reply limit; later steps read the conversation; chat cannot give a sign-off or stop a mission; replies are metered; Discord posts arrive in order under each robot's name, against a local stub server; rate limits are waited out and a deleted webhook is dropped; slow posting at the end loses nothing; topics are reused, capped and become one forum post each, and fall back to the main channel when the forum refuses; no robot writes in a forum before it acknowledged every forum's purpose, and only a clear yes from the check lets a message in; robots cannot ping anyone; the webhook address never appears in an error. |
| `tests/test_bots.py` | 33 | Discord bots (ADR-023) | Each bot checks in, pins it and acknowledges the owner's posts once, also after a restart; only the owner's account can veto; two copies are never active together, tried in random orders down to single requests; the setup check names what is missing and never shows a token; a bot stays online, reconnects, and stops when Discord refuses it for good. |
| `tests/test_research.py` | 6 | research stages (ADR-024) | Exact quotes pass; a wrong quote brings in a peer; unresolved research stops the mission and is repeated on resume; a backup takes over without credit. |
| `tests/test_capabilities.py` | 12 | capability negotiation (ADR-012) | The negotiated capability record is the first paper-trail entry; `LEAGUE_CONTEXT_CHARS` overrides the context budget with a 4000-char minimum viable prompt; a reply that fails JSON parsing gets one bounce-back retry before the stage is marked `degraded`; an oversized prompt degrades explicitly (chunk once, then drop older stages) with `context_degraded` recording the exact actions. |
| `tests/test_prompt_export.py` | 19 | prompt export (ADR-013) | The transform and provenance header; diff gating (check-only exits 1 on drift, `--write` touches only changed packs and removes stale ones); runtime-only de-personalization with a visible SKIP; the peer-calling and task-completion standing orders ride along in every pack; the CLI subcommand. |
| `tests/test_check_shipping_rules.py` | 10 | shipping-rules CI check | Throwaway git repositories run `tools/check_shipping_rules.py` exactly as CI does, covering the changelog rule (code/docs changes need an Unreleased entry), the de-personalization pattern from runtime configuration, binary files, and the first-push skip. |
| `tests/test_customization.py` | 17 | mission-level customization (ADR-014) | Custom roles and extra standing orders validate and apply; the `owner` role is protected; bad keys, empty prompts and empty orders are rejected; an end-to-end run with a custom role and extra orders reaches the adapter with the base orders still embedded. |

</details>

## How the suites are built (and why)

- **Mock-first, no network.** The `mock` adapter is deterministic and
  offline; its `simulate_failures` field injects gate failures so
  bounce-back routing is tested without paying for or depending on a live
  model. The live adapters' HTTP behavior is tested against a stub server
  that speaks each wire format locally.
- **Independent fixtures.** Test missions are written independently of the
  code under test's assumptions (a League-wide lesson: a matching bug in
  code and fixture hides itself).
- **Regressions pin live-run findings.** When a live mission surfaces a
  real bug, it gets a regression test before the fix is called done:
  the closed-stdin EOF crash (`test_cli_eof.py`) and the generic `owner`
  role pin are the two examples so far.
- **Behavior is pinned by shape tests.** The default pipeline's stage order,
  gate types and bounce targets are pinned by tests, so a well-meaning edit
  that silently reorders quality gates fails the suite.
- **Honest failures stay honest.** When a test expectation was wrong and the
  code right (resume legitimately re-asking the final gate costs 2 calls,
  not 1), the expectation was fixed and the behavior documented, not the
  reverse.

## Verification history by version

| Version | Tests | What was newly verified |
|---|---|---|
| v0.1.0 (2026-11-26) | 20 | The founding suite: gates, pipeline routing, block/recover behavior, spec validation, mock adapter determinism, paper trail, paced Mistral adapter. |
| v0.1.1 (2026-11-26) | 21 | Regression pin: the final-gate role is the generic `owner`, never a person's name. |
| v0.2.0 (2026-11-27) | 25 | UAT stage (Fry) between QA and release-prep, its bounce-to-implementer recovery, the debrief stage running only after sign-off, pipeline shape pins. |
| v0.3.0 (2026-11-27) | 41 | Cost controls (ADR-008): metering, `lite` profile, model tiering, context trimming, `--resume`; 16 new tests. |
| v0.4.0 (2026-11-27) | 54 | Prototype-first gates (ADR-009): required `interfaces` field, gate order, prompt substitution; 13 new tests; existing suites updated for the new first-human-gate position. |
| ModelPort seam (2026-11-27) | 76 | The 11-adapter transport seam (ADR-010) against a stub HTTP server: request shapes, auth, retries, normalization; 22 new tests. |
| v0.5.0 (2026-11-27) | 91 | Memory and latency (ADR-011): streaming, output cap, pre-flight probe, parallel audit group, curated context, incremental paper trail; 15 new tests. |
| CI standing rules (2026-11-28) | 101 | The changelog and de-personalization rules enforced by CI, tested the way CI runs them (`tests/test_check_shipping_rules.py`, 10 new tests). |
| Phase 2 (2026-11-29) | 113 | Capability negotiation and explicit degraded modes (ADR-012); 12 new tests. |
| Phase 3 (2026-11-29) | 130 | Diff-gated prompt export (ADR-013); 17 new tests. |
| Standing-order pack sync (2026-11-29) | 132 | Pack export pins the peer-calling order; 2 new tests. |
| Customization (2026-11-29) | 149 | Mission-level team customization (ADR-014): custom roles and extra orders; 17 new tests. |
| Handoffs (2026-12-23) | 180 | Full handoffs, replay after a fix, prompt packs at runtime (ADR-016): 25 new tests. |
| High Council (2026-12-23) | 183 | The High Council as the closing stage of both profiles (ADR-017): 3 new tests. |
| Live-run fixes (2026-12-25) | 185 | Streamed replies from reasoning models parse; QA receives the test code: 2 new tests. |
| First live mission fixes (2026-12-26) | 187 | A whole small build reaches every reader; plain-sentence decisions no longer crash a run: 2 new tests. |
| Real test runs (2026-12-26) | 211 | The robots' tests run in a sealed sandbox and decide the gate (ADR-018): 24 new tests. 11 of them need a real sandbox and are skipped by default: 6 run when `SANDCASTLE_HOME` points at a SandCastle checkout, 5 when `LEAGUE_CONTAINER_TESTS=1` is set (Docker or Podman). |
| Second live mission fixes (2026-12-26) | 214 | Skipped tests are named and never count as passed; release planning sees every open condition; cut lists say so: 3 new tests. |
| Claude by default (2026-12-26) | 222 | A mission that names no adapter runs on Claude, or stops with a clear message when there is no key (ADR-019). Requests fit current Claude models; cut-off and declined replies are errors. |
| Design panel (2026-12-28) | 262 | Models from other providers review the design and the prototype (ADR-020). New `openai` and `openrouter` adapters. Checked against local stand-ins, not yet against the live services. |
| Team chat (2026-12-27) | 254 | The robots answer each other between steps, and Discord shows it (ADR-022): 32 new tests. |
| Chat topics (2026-12-29) | 269 | Robots can open topics, shown as posts in a Discord forum; the last messages of a run are no longer lost: 15 new tests. |
| Forums with one purpose (2026-12-29) | 286 | Robots acknowledge what each forum is for, and subjects do not cross between forums: 17 new tests. |
| Archive (2026-12-29) | 296 | Each step's work goes to an archive forum with its category and version; secrets are held back; the owner is mentioned when needed: 10 new tests. |
| Discord bots (2026-12-29) | 329 | One bot per robot with attendance check and owner veto, and a hosted copy that can take over (ADR-023): 33 new tests. |
| Everything together (2026-12-30) | 376 | Design panel, backup models, team chat and Discord bots in one version, plus research stages (ADR-024) and a reply length cap: 7 new tests. |

## Live-run validation

Unit tests prove the mechanics; live runs prove the harness with real
models. The harness has been exercised end to end with the Mistral adapter
(`mistral-small-latest`) several times:

- A **completed live run** issued genuine NO-GOs from the reviewer (twice),
  both of which bounced to the implementer with findings before a GO: the
  gates judge real output, they are not rubber stamps.
- A **blocked live run** was kept and its cost analyzed: an ambiguous gate
  flag definition made the tester honestly report `tests_passed=false`,
  and the gate correctly bounced three times and blocked. The lesson (define
  gate flags explicitly in stage tasks) is baked into the example mission
  and the README.
- **Real bugs found in live runs and fixed with regression tests:**
  the closed-stdin EOF crash at the human gate; reasoning models returning
  content lists (now normalized); socket read timeouts (now retried with
  backoff).
- A **full real mission** (the League Image Decoder v0.1, 36/36 tests of
  its own) ran through the entire pipeline with genuinely reasoning roles,
  caught two real bugs along the way, and stopped correctly at the human
  gate until sign-off.
- `examples/missions/live-validation.json` is a deliberately tiny
  lite-profile mission that keeps API spend low, for validating
  cost controls, streaming, metering and the pre-flight probe against any
  real backend before committing to a bigger run.

## Continuous integration

`.github/workflows/tests.yml` runs the full unittest suite on every push to
`main` and every pull request, on a Python 3.11/3.12/3.13 matrix
(`fail-fast: false` so all versions report), on free GitHub-hosted runners:
no new dependencies, no paid services, keeping the zero-infra posture.
Python 3.10 is excluded from CI (EOL October 2026).

## Honest limits

- The mock adapter exercises the pipeline, gates and paper trail, but its
  stage outputs are placeholders: it does not design, build or judge
  anything.
- Of the live adapters, only `mistral` has been validated against a real
  backend. The other nine (anthropic, google, ollama, openai-compat,
  openclaw, qwen, deepseek, glm, kimi) are verified against local stub
  servers, not live providers.
- Live-run cost figures are metered since v0.3.0, but the mock reports zero
  usage: dry-run cost is always $0 by construction, not by measurement.
- The first CI run's status must be confirmed in the repository's Actions
  tab; the GitHub integration used to push does not expose workflow-run
  status.

---

*Documentation owner: Robot 1-X, League of Robots. Last verified against
the repo at v0.6.0 + Unreleased (376/376 tests passing, counted per suite
in the source; the suite table above, CHANGELOG, ADR-012/013/014 and the
workflow file checked against the source on 2026-11-29). Feedback: open an
issue in this repository.*
