# Session Log — 2026-11-26

Record of the League of Robots' working session with the mission owner,
preserved as part of the project history.

## Mission 0 (pre-project): Gmail inbox cleanup

- Goal: archive inbox emails older than 2024-01-01 (~1,500+ threads).
- Finding: Gmail API rate limits allow only a handful of modify calls per
  minute; bulk archiving through the agent was infeasible (2 archived as a test).
- Resolution: the owner archived via Gmail's own search + bulk archive
  (`before:2024/01/01`, select all, archive).
- **Lesson (now a standing preference, also ADR-003):** space out calls to
  external APIs when working with large datasets or complex operations; pace
  requests, respect rate limits, prefer steady batches over bursts.
- Saved to Personal Knowledge topic `tool-and-api-usage`.

## Mission 1: League of Robots agent harness

**Goal:** build an agent harness that runs tasks through the League as an
orchestrated workflow with quality gates.

**Team and flow:** Bender (supervisor) → Borax (architect) → Clamps (implementer)
→ Tinny Tim (tester) → Robot Santa (review) → URL (security) → Eddie (QA) →
Robot 1-X (docs) → owner's final gate.

**Design (Borax, approved by the owner):**
- Python CLI, `league-harness`, mission specs as JSON, zero dependencies.
- Pipeline: architect → implementer → test → review → security → qa →
  release-prep → final-gate (reorderable/skippable per mission).
- Gates: `always`, `require_flag` (tests_passed), `require_verdict` (GO/NO-GO),
  `human` (typed APPROVE). Failed gates bounce back to a named stage up to
  `max_iterations`, then block.
- Adapters: `mock` (deterministic dry-run, supports `simulate_failures`) and
  `mistral` (paced requests, exponential backoff on 429/5xx and socket timeouts,
  reasoning-model content normalization).
- Run artifacts: `stages.json`, `decisions.md` (ADRs), `challenges.md`.

**Review and audit outcomes:**
- Tinny Tim: 17 tests at first handoff; final count 20, all passing.
- Robot Santa: found the CLI `--adapter` override writing files next to the
  mission spec — fixed with a temp file; blocker resolved.
- URL: found mission-name path traversal in run-dir naming — fixed with a
  name-validation guard; no secrets in code; audit clean.
- Challenge round: Santa → Borax on recursive bounce routing vs a work queue;
  Borax's rationale (linear, readable paper trail) upheld.
- Eddie: GO — every reported feature verified end-to-end, including a live
  bounce demo (test failed once → bounced to implementer → re-passed).

**ADR summary:** ADR-001 declarative gates/pluggable stages; ADR-002 JSON +
stdlib only + state on disk; ADR-003 paced adapter with backoff; ADR-004
lenient output parsing; ADR-005 generic `owner` role; ADR-006 hand-built
git object store fallback (sandbox lacks the git binary).

## Mission 1.1: de-personalize the final-gate role

- Owner request: make the owner role a generic default instead of a person's name.
- Change: the personal-name role → generic `owner` ("Mission Owner"); default pipeline and
  example spec updated; all prompts/standing orders now say "the mission owner".
- Regression test added pinning the generic role. 20/20 tests passing.
- Version bumped to 0.1.1; ADR-005 recorded.

## Mission 1.2: local git repository + real-world scenario tests

- The chat itself was moved into the League of Robots project in Vibe.
- Repository initialized inside the project at `league-harness/` via
  `tools/make_git_repo.py` (ADR-006; sandbox has no git binary); objects
  verified byte-for-byte with a proper tree parser.
- **Mock-adapter scenario:** payment-export-tool mission with an injected
  review failure; review bounced to implementer, re-passed, interactive human
  gate (typed APPROVE), mission complete.
- **Live Mistral-adapter scenario (mistral-small-latest, paced):**
  1. First attempt blocked at the test gate after 3 bounces — the tester
     agent honestly reported `tests_passed=false` in a planning run. Correct
     gate behavior against an ambiguous flag definition; the lesson
     ("define gate-flag semantics in the stage task") went into the README
     and architecture doc.
  2. Adapter fixes from live testing: reasoning-model content lists
     normalized to text parts; socket timeouts retried with backoff.
  3. Completed run: architect → implementer → test → review (real NO-GO) →
     implementer → review (real NO-GO) → implementer → review (GO) → security
     (GO; RFC 4180, path traversal, secrets findings) → qa (GO) →
     release-prep (GO) → human gate (typed APPROVE) → COMPLETE.
     37 decisions and 17 challenge rounds logged.
- 20/20 unit tests green throughout; all fixes verified before commit.

## Mission 1.3: push to GitHub

- Owner request: push the repository to GitHub.
- The connector's app token cannot create repositories (403 from the
  integration), so the owner created the private repo `league-of-robots`
  manually; the project files were pushed via the GitHub connector as the
  initial commit (ADR-006 note: the hand-built local object store remains the
  local source of truth until cloned on a machine with real git).

## Release status

The harness is pushed to GitHub per the owner's explicit request — this is the
owner-approved publication of the project. Deployment of anything built with
the harness still requires separate explicit sign-off. The project source is
also preserved in the "League of Robots Agent Harness" canvas.
