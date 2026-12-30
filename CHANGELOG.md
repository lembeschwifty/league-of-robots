
# Changelog

All notable changes to the League of Robots agent harness are documented
here. This file is a standing deliverable: **every future version push
must add an entry to the Unreleased section** (League standing rule,
adopted 2026-11-27) — a change that is not in the changelog is not
properly shipped.

Format based on [Keep a Changelog](https://keepachangelog.com/);
versioning follows [Semantic Versioning](https://semver.org/).
Dates are YYYY-MM-DD.

## [Unreleased]

### Added
- **Research stages** (ADR-024): give a stage `research_sources`, and its robot
  proposes a question, answers it from those excerpts and asks a peer when a
  quote does not match. Research without exact quotes stops the mission. The
  daily watch instructions in `AGENTS.md` follow the same steps.
- `LEAGUE_MAX_TOKENS` caps the length of one reply on the OpenAI-compatible
  adapters, for local models without a limit of their own.
- **Models from other providers can review the design** (ADR-020). List them
  under `"design_panel"` in a mission. The robot writes a draft, each reviewer
  reads it independently, and the robot answers every finding and delivers the
  final version. The reviewers' notes on the harness itself are collected in
  `harness-notes.md`. Off by default. Example:
  `examples/missions/design-panel-mission.json`.
- **Backup models** (ADR-021): when an account runs out of credit, Mistral
  takes over the step, then DeepSeek if Mistral fails. This covers the robots'
  own work and the design reviewers. The next sign-off says who did what and
  why. `"backups"` in a mission changes the list.
- Two adapters, now 18: `openai` (api.openai.com) and `openrouter` (one key for
  models of many providers).
- **Team chat** (ADR-022): with `--chat` or `"chat": true`, the robots ask and
  answer each other between steps, and later steps read what was said. Watch it
  live in Discord by setting `LEAGUE_DISCORD_WEBHOOK`; each robot posts under
  its own name and picture. Off by default, because answers are extra model
  calls (at most 3 per step, see `chat_replies` and `chat_model`). Chat never
  changes a verdict or gives a sign-off.
  Robots can also open a topic for a subject that needs a longer talk, at most
  5 per mission, using an open one first. `chat_forums` gives each Discord
  forum one purpose, and `chat_forum` names the one a mission's topics go to.
  Every mission knows the forums `research` and `projects` unless it names its
  own.
  Every robot has to acknowledge the purpose of each forum before it can write
  in a topic, and a model checks each message first: what belongs elsewhere is
  held back, and what has no category goes to the main channel. At the end of a
  run the harness waits until Discord has taken the last messages.
- **Archive of each project's artifacts** (ADR-022): with
  `LEAGUE_DISCORD_FORUM_WEBHOOK_ARTIFACTS` set, the work of each step goes to
  its own Discord forum, one post per project, with its category and version
  and the files attached. Files that seem to hold a secret are held back. The
  new `archive` command does the same for a mission that already ran.
- **The robots' own Discord bots** (ADR-023): the new `bots` command keeps one
  bot per robot online, shown as idle, without model calls. Each introduces
  itself in the attendance channel, pins that and acknowledges the owner's forum
  posts. The owner can veto by replying, and a hosted copy can take over when
  the owner's computer goes silent; only one copy is ever active. `--check`
  lists what the setup still needs. Tested against stand-ins, not yet against
  the real Discord. A `Dockerfile` runs the bots on a hosted service from
  variables alone, and the program waits while the setup is unfinished.
- With `LEAGUE_DISCORD_OWNER_ID` set, the harness mentions the mission owner in
  Discord when a mission waits for a sign-off or is stuck.
- **Real test runs** (ADR-018): set `"run_tests": true` in a mission and the
  harness runs the builder's and Tinny Tim's unittest files after the test
  step. The real result decides the gate, and every later robot and the
  mission owner see it. The code runs in a sandbox with no network and no access
  to your files: SandCastle on Linux, otherwise Docker or Podman. Off by
  default.
  Python projects that use only the standard library.

### Changed
- **Claude is now the default model for the robots** (ADR-019). A mission that
  names no adapter runs on Claude (`claude-opus-5-6`) and needs
  `ANTHROPIC_API_KEY`. Without a key it stops before the first step. The offline
  demo now needs `--adapter mock`. `LEAGUE_ADAPTER` changes the default on one
  computer. Every run starts by naming the model it uses.

### Fixed
- `--resume` no longer counts a failed call or unresolved research as finished
  when the stage has no gate.
- The DeepSeek adapter's default is no longer a retired model name. It is now
  `deepseek-v4-pro`, and streamed replies report their token counts.
- The Gemini adapter's default model is now `gemini-4-hydrogen`; Google no longer
  offers the old default to new users. Thinking tokens, which Google bills, are
  now counted.
- A model may now think for 10 minutes before it answers (it was 4). After that
  the step fails instead of asking, and possibly paying, again.
- The next robots no longer see `tests_passed` from steps that run no tests.
- When a service keeps failing, the error now says what it answered. An empty
  balance at OpenAI stops at once instead of being retried.
- The Gemini key is sent in a header, no longer in the web address, where it
  could end up in logs.
- A reply that is valid JSON but not an object, or a connection that breaks
  mid-reply, no longer crashes the run.
- The Claude adapter works with current Claude models: it no longer sends a
  temperature, which they reject, and its default is no longer a retired model.
  Replies can be 64,000 tokens long (was 8,192). A reply that is cut off or
  declined is reported as an error, and an overloaded service is retried.
- **A real test run no longer calls skipped tests passed.** The result names the
  system, the Python version and each skipped test with its reason. If every
  test was skipped, the test step fails.
- Lists passed between robots kept only their first 10 entries, without saying
  so. They now keep 25, and a longer list says how many are missing.
- Flexo (release planning) now receives the tests, the security review and the
  quality review in full, so he can see which conditions are still open.
- With `"run_tests": true`, the robots are asked to hand over a README and other
  files the project ships as real files, not only Python code.
- Removed a rule that appeared twice in the packs of Malfunctioning Eddie (the
  verdict contract) and the Robot Devil (task completion), left over from the
  last pack merge.
- Live runs crashed on the first reply from a reasoning model such as Mistral
  Large 4, now Mistral's default: its streamed "thinking" arrives as a list of
  parts. The harness now keeps the answer and drops the thinking, as it already
  did for replies that are not streamed.
- Malfunctioning Eddie (QA) now receives the test code in full. He was asked to
  judge quality with only a summary of the tests.
- Complete work reaches the next robots. The first live mission cut a small
  tool's build at 16,000 characters, so the tester and reviewers never saw its
  README or all of its tests. The limit is now 60,000 per work product (a second
  mission's build was 47,000), and the default context budget went from 60,000
  to 240,000 characters to hold it. If
  your model has a small context window, set `LEAGUE_CONTEXT_CHARS=60000`.
- A robot that wrote its decisions or challenges as plain sentences crashed
  the run. They are now recorded as written.

### Changed
- **Handoffs repaired** (ADR-016): every role now receives the work it
  depends on in full (design, latest build, its own previous attempt)
  instead of a 500-character summary, through a new `deliverable` field in
  the stage output. Text over 16,000 characters is cut with a visible marker.
- **Fixes are re-checked** (ADR-016): when a gate fails, the run goes back to
  the bounce target and then forward again through every step in between. A QA
  rejection now reaches the builder, and fixes after review, security or UAT
  are re-tested. Owner sign-offs already given and stages marked
  `"replay": false` (the prototype) are not repeated.
- **`max_iterations` counts failures of a gate across the whole run**, and the
  run blocks on the last one instead of paying for one more fix first.
- **Built-in roles run on their full prompt packs** from `prompts/`
  (ADR-016). Set `"prompts": "short"` in a mission for the previous short
  prompts. Live runs send more input tokens per call than before.
- The mission description, `goal` and target interfaces reach every stage.
  `goal` was previously ignored.
- A `bounce_to` that points at a later stage is now rejected at validation.
- `--resume` reuses the latest attempt of a stage, and only when it ran after
  the latest attempt of the stage before it.

- **Ten prompt packs brought up to date with the member skills**: secure-coding
  rules for Clamps, QA practices for Eddie, verification checks for Robot
  Santa, retry and cost rules for Bender, inference-baseline checks for Blind
  Joe, the Don Bot, the Robot Devil and Farnsworth, task completion for
  Hedonismbot, and a wording trim for Calculon. Rules that exist only in the
  packs of URL, Robot 1-X and the Robot Devil were kept.

### Added
- **The High Council prompt pack** (`prompts/league-high-council.md`), the
  21st pack: the Robot Elders recommend models and packages at mission intake.
- **The High Council closes every mission** (ADR-017): new `council` role and
  a final `high-council` stage in both profiles, after the debrief. It
  recommends models and packages for the next mission, proposals only. The
  debrief and the council now receive the metered model use per stage.
- Mutual respect, teamwork and sub-agents in `BASE_STANDING_ORDERS`, so the
  harness carries the same ten orders as the member skills.
- A note in every system prompt on what a role can and cannot do in one text
  request, so no role claims to have run something it only read.
- Each entry in `stages.jsonl` records the prompt's source and a short hash.
- `tests/test_handoffs.py`: 28 tests.

### Changed
- **README rewritten in plain language** (wording only, facts unchanged):
  now follows the League README standard section order (pitch → what it
  does → requirements → tested quick start → usage → honest limitations →
  Q&A → for developers → security note → license → footer), adds a plain
  definition of quality gates, and lists all 11 backends with their exact
  environment variables and default models (verified against
  `league_harness/model_ports.py`).

<!-- New entries go here. Move them under a version heading when a version
     ships, and summarize them in docs/architecture.md if they are a
     significant design decision (new ADR). -->
- **Farnsworth watchdog repo vendored under `farnsworth/`**: a copy of the standalone Professor Farnsworth build-watchdog repo (`LICENSE`, `PROMPT.md`, `README.md`, `templates/`) merged into this repo at `farnsworth/`. The source repo is left unchanged.

### Added
- **Five new ModelPort adapters bring agent-SDK surfaces into the harness** (ADR-015; registry now 16 adapters, still zero third-party dependencies):
  - `mistral-agents` — a new port family (`MistralAgentsPort`) speaking the Mistral Agents API wire behind the official `mistralai` SDK's `client.agents.complete()`: `POST /v1/agents/completions` with `agent_id` + messages, chat.completion-shaped response, same SSE choices-delta streaming. Config: `MISTRAL_API_KEY` (required), `MISTRAL_AGENT_ID` (required, or the mission's `model`), `MISTRAL_BASE_URL`. The agent's instructions/tools/connectors stay on the agent; the stateful Conversations API is out of scope for the stateless seam.
  - `huggingface` — Hugging Face Inference Providers router (`https://router.huggingface.co/v1`), the exact OpenAI-compatible endpoint `huggingface_hub`'s `InferenceClient` and smolagents' `InferenceClientModel` call. Config: `HF_TOKEN` (required, free tier works), `HF_MODEL` (default `Qwen/Qwen3-32B`, Hub ids with optional `:provider` suffix), `HF_BASE_URL`.
  - `vllm`, `llamacpp`, `lmstudio` — named localhost presets for the standard open-weight serving stacks (default ports 8000/8080/1234, no key, fail-fast local preflight); each requires its served model name like ollama. Config: `VLLM_URL`/`VLLM_MODEL`, `LLAMACPP_URL`/`LLAMACPP_MODEL`, `LMSTUDIO_URL`/`LMSTUDIO_MODEL`.
  - Tests: registry pins updated to 16; new wire tests against a local stub server for the agents endpoint (request shape, auth, usage, agent-id requirement), the HF router defaults, and the three local presets, plus an SSE streaming test for the agents endpoint. Full suite green locally: 155 tests (`python -m unittest discover -s tests`). Docs: README adapter table, `docs/architecture.md` (ADR-015), `docs/index.html` adapter/ADR/test sections, `AGENTS.md` registry list.

- **AGENTS.md added at the repo root**: agent-contributor guidance summarizing the latest League universal settings (ten standing-orders blocks, owner's laws, universal professional rules, foundation mechanisms, harness-level config pointers) and the daily per-member research watch (all 20 members, staggered daily agents, focus areas, data-first week and standing rules for research agents). No code changed.
- **Verbose output toggle on the site's demo runs**: a pill switch,
  off by default, on both demo sections; when enabled it shows the complete
  per-stage records (`stages.json`, verbatim) from the real mock-adapter
  demo runs, including gate verdicts, findings, bounce routing and usage
  meters for every stage.
- **iZac, the Orchestrator, joins the League (19th member)**: canonical
  role skill `league-orchestrator-izac` — synchronization and orchestration
  of all members on multi-member efforts: one shared picture, sequenced
  and paced handoffs, no dropped or duplicated work, sync rounds during
  parallel work. Sits alongside the supervisor (owner decision): Bender
  decides, iZac orchestrates; no task assignment, gate ownership or
  verdict authority. Exported as the 19th prompt pack
  `prompts/league-orchestrator-izac.md`; pack list in `docs/prompts.md`
  updated to match.

### Changed
- **README highlight reworded (owner request, Nov 29 2026)**: the last
  "Why use the League of Robots?" bullet (self-verification) now reads as
  one plain active sentence - a 149-test suite runs in CI on every push
  and pull request, and that same CI mechanically enforces the standing
  rules (changelog, de-personalization) - facts unchanged.
- **Harness standing-order sync + testing record refresh (Nov 29 2026)**:
  `BASE_STANDING_ORDERS` in `league_harness/agents.py` gained the **Task
  completion** order (owner's decision, added to the League skills and packs
  earlier the same day), so harness-run roles inherit it on every backend:
  a completed member goes about its business — no lingering on standby,
  no monitoring after the handoff — and can be called back by peer calling;
  the sign-off gate is untouched. Full suite re-run green (149 tests). The
  Pages site's standing-orders section gained the same order, and
  `docs/testing.md` — stale since v0.5.0 (91 tests, 7 suites) — was
  refreshed to the current record: 149 tests across 11 suites, the four
  suites the page was missing (capabilities, prompt export, shipping-rules,
  customization), the verification-history rows since v0.5.0, and the
  current verification footer.
- **README friendliness pass (owner request, Nov 29 2026)**: the README
  dropped its two run-transcript drop-downs and its long accessibility
  footnote (the deep-dive site already carries the run demos, and the
  failure demo gained the step-order line so no fact was lost), trimmed the
  quick-start to the one command that matters plus one sentence pointing at
  `validate` / `lite` / `--resume`, and shortened the paper-trail and
  verification-footer prose (13.6 KB to 12.1 KB, facts unchanged). Stale
  counts corrected everywhere (they had drifted in a parallel session):
  149 tests across 11 suites (counted per suite in the source, including
  `test_customization.py`), 20 prompt packs, fourteen ADRs. The
  "Customizing the team" README section and the site's `#custom` section
  were restored after a parallel rewrite dropped them while the feature
  and its tests remained shipped (ADR-014 is in `docs/architecture.md`).
- **Standing order: Task completion (owner's decision)**: once a member
  completes its task, it can safely go about its business — completion
  ends its duties for the mission (no lingering on standby, no monitoring
  after the handoff is accepted); completed work still ships only through
  the owner's sign-off gate, and a gone-about-its-business member can be
  called back by peer calling. Block added verbatim to all 19 member
  skills; standing-orders sections re-verified hash-identical. All 19
  prompt packs regenerated to match. Two latent sync gaps found and fixed
  in the same pass: `league-preacherbot` was missing the Peer calling
  block, and `league-devil-robot-devil` predated the four-layer structure
  and carried no verbatim standing-orders section (full canonical section
  added; its role-specific Operating rules remain above it).
- **Prompt packs resynced to the canonical skills**: every League role
  skill gained the "Peer calling" standing order (owner decision, Nov 29
  2026), so all 18 packs under `prompts/` are regenerated to match;
  `prompts/league-preacherbot.md` is now machine-generated from the
  canonical `league-preacherbot` skill (replacing the hand-drafted copy),
  so the drift check no longer flags it for removal. De-personalization
  fix included: an initialism's abbreviation period followed by a
  lowercase word is dropped ("the mission owner says", not "the mission
  owner. says"); a period at sentence end is kept. 2 new regression
  tests (suite now 132).

### Added
- **Interactive mission-flow walkthrough (owner request, Nov 29 2026)**:
  the GitHub Pages site gained a click-to-follow walkthrough of the mission
  flow (`#walkthrough` on `docs/index.html`): every decision is a real
  choice (approve the prototype or send it back, accept all checks or find
  a problem, APPROVE or block), sent-back work visibly loops to the earlier
  step in the path, and the finished path stays on screen with a
  start-over button. The README embed of the same chart moved behind a
  "Show the mission flow diagram" drop-down, with a one-line link to the
  walkthrough, so the README stays slim (owner request: no big diagram in
  the README).
- **Accessible colored flowchart (owner request, Nov 29 2026)**: the README
  Mermaid chart now carries `accTitle`/`accDescr` screen-reader text,
  color classes with computed-contrast text (all pairs >= 7:1, WCAG AAA:
  blue = team work, yellow = your decision, green = checks, purple = done,
  red = blocked), 16px system font and thicker node borders — and a text
  legend under the chart so no meaning rests on color alone. The GitHub
  Pages site gained visible `:focus-visible` outlines for keyboard
  navigation (Robot 1-X accessibility standard).
- **GitHub Pages deep dive**: `docs/index.html`, a self-contained site
  (enable via Settings → Pages → deploy from the main branch, /docs
  folder) carrying the full technical detail: the 13-stage pipeline, gate
  mechanics, all 11 adapters' configuration, the portable prompt packs,
  cost controls, standing orders, all 13 ADRs and all 130 tests per
  suite — plus two demo runs executed for real against the harness source
  with the mock adapter and `--auto-approve` (Nov 29 2026): a happy-path
  build of a small CLI tool (`examples/missions/demo-toc-tool.json`, 13
  calls, complete) and the same mission with a simulated test failure
  (`examples/missions/demo-toc-tool-with-failure.json`) showing the
  test → implementer → test bounce-back (15 calls, complete).
- **Peer calling standing order**: any member may call on fellow members
  directly for help with the current mission, without waiting for the
  mission owner's input — the calling member stays accountable for the
  outcome, the call inherits all standing orders, and nothing ships
  without the owner's final sign-off. Embedded in `BASE_STANDING_ORDERS`
  so every role inherits it on every backend (owner directive, Nov 29
  2026; also synchronized into all 16 League member skills).
- **Preacherbot, the document nagger, joins the League**: canonical role
  skill `league-preacherbot` — spelling and comprehension review of
  READMEs and docs (invocation: "Review the good books"), a
  Poor/Good/Excellent clarity rating, and a closing sermon of recommended
  next steps addressed to the members whose specialties the findings
  touch — exported as the 18th prompt pack
  `prompts/league-preacherbot.md`; the pack list in `docs/prompts.md` is
  updated to match.
- **Capability negotiation and explicit degraded modes (cross-platform
  Phase 2, ADR-012)**: every adapter is negotiated before the first stage
  (streaming, JSON mode, context and output limits) and the negotiated
  record is the first entry in the run's paper trail. `LEAGUE_CONTEXT_CHARS`
  (default 60000) overrides the context budget; budgets below the 4000-char
  minimum viable prompt are rejected fail-fast. A reply that fails JSON
  parsing gets one bounce-back retry — the full original prompt plus the
  rejection — before the stage is marked `degraded`. A prompt that exceeds
  the negotiated budget degrades explicitly: oversized entries are chunked
  once with honest markers, older stages drop only after, and the stage
  output records `context_degraded` with the exact actions taken. 12 new
  tests in `tests/test_capabilities.py`. (This entry is backfilled on
  2026-11-29: the feature shipped in commit `645b3a4` without its changelog
  entry, which this entry now supplies.)

- **Prompt packs (cross-platform Phase 3, ADR-013)**: `export-prompts` CLI
  subcommand backed by `league_harness/prompt_export.py` — a diff-gated
  export of the League role skills to provider-agnostic `prompts/<role>.md`
  packs. Check-only by default (exit 1 on drift, CI-friendly); `--write`
  touches only changed packs and removes stale ones. De-personalization is
  runtime configuration only (`OWNER_NAME` env var or `--pattern`), never
  embedded in the repo; unconfigured prints a visible SKIP. Ships with the
  first export snapshot of all 17 packs plus `docs/prompts.md` (pack list,
  per-backend usage) and a README section.

### Changed
- **Flowchart transparent background + new blue/green/red palette
  (owner requests, Nov 29 2026)**: `docs/mission-flow.svg` dropped its
  full-canvas white rectangle (the chart now renders on GitHub's light and
  dark themes alike) and moved to a fresh computed-contrast set with blue,
  green and red at its core: blue `#dbeafe/#1d4ed8/#1e3a8a` = team work,
  amber `#fef3c7/#b45309/#78350f` = your decisions, green
  `#d1fae5/#047857/#064e3b` = quality checks, teal
  `#ccfbf1/#0f766e/#134e4a` = done, red `#fee2e2/#dc2626/#450a0a` =
  blocked; every text/fill pair stays >= 7:1 (WCAG AAA). The README legend
  now says amber/teal to match.
- **Flowchart format corrected (owner request, Nov 29 2026)**: the README
  mission-flow diagram moved from Mermaid to a hand-authored SVG
  (`docs/mission-flow.svg`): a real `<title>`/`<desc>` for screen readers,
  alt text on the embed, the same computed-contrast color palette (>= 7:1),
  2px borders, 15px system text, and a white background so the chart stays
  readable in GitHub dark mode. Same nine nodes, same two loops back
  (rejected prototype, failed checks), same final gate.
- **README slimmed (Don Bot pass, owner request)**: the adapters,
  prompt-packs, cost-controls, adding-a-role, standing-orders, ADR and
  test-suite sections moved to the GitHub Pages site (facts unchanged,
  ~14 KB shorter); a "Going deeper" section and inline links point to
  the site; `--adapter` and repository-map references updated.
- README flowchart redesigned for comprehension (owner request, Nov 29
  2026): nine plain-language nodes instead of ten numbered stage boxes -
  describe the task, plan + prototype with your approval, build, the
  five quality checks as one "All checks pass?" decision (failures loop
  back to the build), your final APPROVE gate, done-with-report or
  blocked - so the two ideas that matter (work goes back, not forward;
  nothing ships without your OK) read at a glance.
- Technical reference reorganized by task (mission spec → gates → default
  pipeline → exit codes → backends → prompt packs → cost → extending →
  guarantees → verification → repository map); "Architecture and history"
  renamed to "Repository map"; the pitch line now says "this agent harness"
  and the section intro states the ordering (owner request, Nov 29 2026).
- README pitch line rewritten to reflect the current repo (11 backends,
  paper trail with measured cost, portable prompt packs) and the
  "In one sentence" label removed (owner request, Nov 29 2026).
- **README refresh (Robot 1-X)**: the README now covers cross-platform
  Phases 2 and 3 — the stale mission-spec adapter note points at the full
  11-adapter registry; ADR-012 and ADR-013 added to the ADR table; the test
  table covers all 10 suites (91 → 130 tests, counted per suite in the
  source); a new "Portable prompt packs" section documents `export-prompts`
  with a collapsible list of the 17 shipped packs; `prompts/` and
  `docs/prompts.md` added to the architecture list; the send-back example
  is now a collapsible drop-down; the verification footer updated to
  v0.6.0 + Unreleased (2026-11-29).

- **README lean pass (Don Bot + Robot 1-X, 2026-11-29)**: a new "Why use
  the League of Robots?" section leads with 8 owner-verified highlights
  (human release gate, bounce-back quality gates, paper trail, free
  offline dry runs, 11-backend portability, prototype-first, cost
  controls, 130-test CI). Bloat reduced without changing any fact:
  duplicated paper-trail file descriptions merged, the full run
  transcript and stage-order example moved into collapsible drop-downs,
  the standing-orders list condensed to one paragraph, and adapter/
  prompt-pack/pipeline prose tightened (front-load, one job per
  sentence). Required README-standard sections (requirements, tested
  quick start, honest limitations) kept intact; pack count updated to 18
  after Preacherbot's export.
### Fixed
- `tests/test_check_shipping_rules.py`: `SCRIPT` was resolved relative to the
  test-runner's cwd, so the subprocess could not find
  `tools/check_shipping_rules.py` when the sandbox changed directory — the
  path is now anchored to the test file's parent directory, so the script is
  found regardless of the caller's cwd.

## [0.6.0] - 2026-11-29

### Added
- **CI enforcement of shipping standing rules**: `tools/check_shipping_rules.py`
  (stdlib-only) plus a `shipping-rules` job in `.github/workflows/tests.yml`.
  Two standing rules are now mechanically enforced instead of remembered:
  (1) *changelog* — a push or PR that changes code paths (`league_harness/`,
  `tests/`, `docs/`, `tools/`, `examples/`, `.github/`) must also update
  `CHANGELOG.md` and carry an `## [Unreleased]` section, or CI fails;
  (2) *de-personalization* — no occurrence of the mission owner's personal
  name anywhere in the tracked files; the forbidden pattern is supplied at
  runtime via the GitHub repo variable `OWNER_NAME` (or `--pattern`) so the
  name itself never lives in the repository. The changelog comparison range
  is the push's `before..after` (or the PR base) and skips cleanly on a
  branch's first push. 10 new tests in `tests/test_check_shipping_rules.py`
  build throwaway git repositories and run the script exactly as CI does.

- **Continuous integration**: GitHub Actions workflow (`.github/workflows/tests.yml`)
  running the full unittest suite on every push to `main` and every pull
  request, on a Python 3.11/3.12/3.13 matrix (`fail-fast: false` so all
  versions report). Python 3.10 is excluded (EOL October 2026). Uses free
  GitHub-hosted runners only — no new dependencies, no paid services,
  keeping the zero-infra posture.

- **Live-validation example mission**: `examples/missions/live-validation.json`,
  a deliberately tiny lite-profile build (mission-level model
  `mistral-small-latest`) sized for ~$0.01–0.05 of API spend, for validating
  the cost controls, streaming, metering and pre-flight probe against a real
  backend. Dry-run verified against the mock adapter (complete, 10 calls,
  usage blocks on every stage).
- **Testing and verification doc**: `docs/testing.md`, the complete record of
  how the harness is verified: all 91 tests per suite, test philosophy,
  verification history by version, live-run validation, CI, and honest
  limits. Linked from the README.
- **README standard for every League-built project**: `docs/readme-standard.md`,
  the standard template every deployment built with this harness (or the
  League skills) drafts its README with: a fixed section order (one-sentence
  pitch, what it does, requirements, a tested quick start, task-oriented
  usage, honest limitations up front, Q&A troubleshooting, for developers,
  security note, license, maintenance footer) plus writing rules
  (human-readable by default, product-neutral public READMEs, no owner
  names, docs passes never change facts, every push verified by read-back).
  Distilled by Robot 1-X from the document-review techniques applied across
  the deployed repos; adopted at the mission owner's request (Nov 29 2026).

### Changed
- Documentation review (Robot 1-X): README stale counts fixed (the "41 tests"
  quick-start comment and the v0.3.0 verification footer now say 91);
  ADR-010/ADR-011 added to the ADR table ("eight ADRs" now eleven); exit
  code 2 documented; the default-pipeline table rejoined (the concurrency
  note was splitting the table in two); CI and Python-version notes added;
  `docs/architecture.md` component tree gained `model_ports.py`.
- README and `docs/testing.md` long reference lists are now collapsible
  `<details>` drop-downs (the 11-adapter list, the test-suite tables and the
  ADR table), keeping the pages scannable without losing detail.

## [0.5.0] - 2026-11-27

### Added
- **Memory and latency work (ADR-011)**: streaming transports (on by
  default; `LEAGUE_STREAM=0` opts out) for every live port — SSE for the
  OpenAI-compatible, Anthropic and Gemini wire formats, NDJSON for Ollama's
  native API — with a hard output cap (`LEAGUE_MAX_OUTPUT_CHARS`, default
  100000); a 2s local pre-flight probe so a dead local endpoint fails in
  seconds with a clear message; curated stage context (recent output minus
  paper-trail fields, strings clamped, lists capped, compact JSON
  serialization instead of `indent=2` plus a blind slice); a shorter output
  contract for verdict-only roles; an incremental `stages.jsonl` paper
  trail (O(1) appends; pretty `stages.json` still written at finalize,
  resume falls back to the jsonl); and declarative `parallel_group` stage
  groups — the default pipeline now runs `review` and `security`
  concurrently as one `audit` group with merged gates and a shared bounce
  target (validated up front: no human gates in a group, no singletons, no
  divergent bounce targets).
- **ModelPort seam + adapter registry (ADR-010, cross-platform Phase 1):**
  the adapter layer split into a provider-agnostic transport seam and a
  shared stage adapter. 11 named adapters: `mock`, `mistral`, `anthropic`,
  `google`, `ollama` (dedicated, native /api/chat, localhost default, no
  key), `openai-compat` (generic open-source/local route: vLLM, llama.cpp,
  LM Studio, OpenRouter), `openclaw` (OpenClaw Gateway's OpenAI-compatible
  chat/completions endpoint; loopback-only, operator-equivalent,
no model
  required), and the named open-source model presets `qwen`, `deepseek`,
  `glm` (default model GLM 5.3 Flash) and `kimi` (Kimi K3, Moonshot), all
  over the shared OpenAI-compatible transport. Config stays 12-factor:
  env-var keys and base URLs, never in specs or code; localhost endpoints
  never require a key and use a shorter (30s) timeout so a silent local
  endpoint fails fast; every live adapter validates config at build time
  (fail fast with a clear message). All wire formats, retries, pacing and
  usage normalization live in `league_harness/model_ports.py`; prompt
  building, the output contract and JSON parsing live in the shared
  `StageAdapter`. `MistralAdapter` is unchanged in behavior (now the
  OpenAI-compatible transport pointed at the Mistral registry entry).
- `build_adapter` and the CLI `--adapter` flag accept all 11 adapter names,
  not just `mock` and `mistral`.

- **Prototype-first gates (ADR-009):** every mission now passes through
  `interface-signoff`, `prototype` and `prototype-review` stages between
  the architect and the implementer, in both the `full` and `lite`
  profiles. The interface sign-off asks the mission owner to approve the
  declared target interfaces (UI / CLI / both) before any build code is
  generated; the prototype stage delivers a prototype for the owner's
  initial review; the prototype review gates the full build on the
  owner's approval. Owner prompts may use a `{interfaces}` placeholder
  that the harness fills with the mission's declared interfaces.
- The base standing orders embedded in every role's system prompt now
  include the prototype-first order.
- Tests: `tests/test_prototype_gates.py` (13 tests) covering spec
  validation, pipeline shape in both profiles, gate blocking behavior,
  prompt substitution and the example specs.
- The CLI now rejects an invalid mission spec with a clean
  `invalid mission spec: ...` error (exit code 2) instead of a
  traceback — surfaced by the new required field.

#
## Changed (BREAKING)
- **`interfaces` is now a required mission-spec field** (a non-empty list
  of `ui` and/or `cli`, no duplicates). Existing specs must add, e.g.,
  `"interfaces": ["cli"]`. Both example mission specs were updated.

## [0.3.0] - 2026-11-27

Cost controls, from the first post-deployment debrief's ranked backlog
(ADR-008). Until this version, mission cost could only be estimated.

### Added
- **Metered token usage (R1):** every stage output carries a `usage`
  block (`input_tokens`, `output_tokens`, `model`; the mock adapter
  reports zeros so the shape is uniform across dry and live runs);
  `stages.json` ends with a summed `cost` block; the CLI prints
  `cost: N LLM calls, X input tokens, Y output tokens` after every run.
- **Lite profile (R7):** `"profile": "lite"` runs a 7-stage bench for
  small missions — review absorbs the security checklist, QA absorbs
  UAT and release checks — with every quality verdict still gating
  before the human sign-off. New example: `examples/missions/lite-mission.json`.
- **Per-stage model tiering (R3):** a stage (or the whole mission) may
  set `"model"`, passed to the mistral adapter; `MISTRAL_MODEL` is the
  fallback.
- **Context trimming (R4):** only the most recent stage output travels
  verbatim; earlier stages travel as summary entries under the
  mission's `context_budget` (default 4000 chars), bounding input
  tokens on long pipelines.
- **Resume (R5):** `--resume` reuses stages that already passed their
  gate in the same run folder and replays only from the first
  unfinished stage. Resumed stages are marked `resumed` and excluded
  from the new-LLM-call count. The human gate always re-asks.
- 16 new tests in `tests/test_cost_controls.py` (41 total).

### Changed
- The debrief stage task now points at the metered `cost` block so
  debriefs report cost from data, not estimates.
- README gained a Cost controls section; the test table and
  defaults table cover the new settings.

### Process rules adopted
 with this version (not code)
- Run every mission mock-first before any live run (R2).
- Batch repository operations: single-commit pushes, verification by
  commit SHA plus targeted spot-checks instead of full byte read-backs
  (R6).
- Keep the zero-infra posture; free-tier CI only unless a mission
  requires more (R8).

## [0.2.0] - 2026-11-27

UAT, debrief and the six-phase flow.

### Added
- **UAT stage (Fry, ADR-007):** `uat` gate between QA and release prep,
  `require_verdict` GO, bounces to the implementer; walks standard-user
  and edge-case journeys end to end.
- **Debrief stage (ADR-007):** post-sign-off, always-pass; records the
  end-to-end mission review, issues found and solved, total cost to
  deploy, and recommendations.
- `docs/phases.md` and light/dark phase-picture SVGs; README phase
  diagram updated.

### Changed
- Docs renumbered to the six-phase flow: QA (Eddie then Fry) completes
  before any release work; release runs through the final gate to
  "repo pushed to GitHub"; the debrief runs after the repo push.
- Dark phase-picture SVG: two invisible-text bugs (dark title on dark
  background, light pill text on light pill) found by read-back and
  fixed.
- De-personalization: every remaining mention of the owner's name
  replaced with generic "mission owner" wording (graphics, session
  logs, tests).
- 25 tests (up from 20).

## [0.1.1] - 2026-11-26

### Changed
- The final-gate role is the generic `owner` ("Mission Owner") instead
  of any person's name (ADR-005); default pipeline, example spec,
  prompts and standing orders updated, plus a regression test pinning
  the generic role.

## [0.1.0] - 2026-11-26

Initial release.

### Added
- Zero-dependency Python CLI running mission specs (JSON) through the
  orchestrated pipeline with quality gates: architect → implementer →
  test → review → security → QA → release-prep → final gate
  (reorderable and skippable per mission, ADR-001).
- Declarative gate types: `always`, `require_flag`, `requi
ne_verdict`,
  `human`; failed gates bounce back to a named stage up to
  `max_iterations`, then block.
- Adapters: deterministic `mock` (with `simulate_failures` for
  rehearsal) and paced `mistral` with exponential backoff on 429/5xx
  and socket timeouts, and reasoning-model content normalization
  (ADR-003, ADR-004).
- On-disk paper trail per run: `stages.json`, `decisions.md` (ADRs),
  `challenges.md` (ADR-002).
- CLI: `run`, `validate`; `--adapter` override via temp file (never
  writes next to the mission spec); closed stdin at the human gate
  blocks with a clear message instead of a traceback.
- `tools/make_git_repo.py`: hand-built git object store for
  environments without the git binary (ADR-006).
- 20 tests; design decisions ADR-001..ADR-006 in
  `docs/architecture.md`; founding session record in
  `docs/session-log-2026-11-26.md`.
