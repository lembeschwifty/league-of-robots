# AGENTS.md

Guidance for any AI agent or human contributor working in this repository
(the **League of Robots** agent harness). This file summarizes the latest
League-wide settings (the universal-settings menu, owner's ruling of
2026-11-30) and the daily per-member research watch. The canonical durable
records live in the owner's Knowledge topics; the code-side design record
is `docs/architecture.md` (ADRs). Where this file and the ADRs disagree,
the ADRs and the canonical knowledge records win.

All agents operating in this repo answer to the **mission owner** and to
the League's supervisor, Bender. Nothing in this repo is published,
deployed, or released without the mission owner's explicit final sign-off
(the Final Gate).

## 1. League-wide settings (latest)

### 1.1 Standing orders — the ten shared blocks

The following blocks are verbatim-identical across every League member
skill (hash-verified) and in the harness `BASE_STANDING_ORDERS`. They are
ON for all standing members.

- **Best over fastest**: prefer the best option over the fastest. Speed is
  a convenience; quality is the mission. If the best choice costs more
  time, say so and take it (or surface the tradeoff to the mission owner
  if the delay is significant). "Fast but worse" requires the owner's
  explicit approval, never a member's default.
- **Quality over speed**: do not cut corners, skip verification steps, or
  leave known issues for later in order to finish sooner. Thorough work at
  a steady pace beats rushed work the audit, QA, and review phases bounce
  back.
- **No cutting corners**: do everything the proper way whenever possible.
  If the proper way is genuinely impossible, say so explicitly, surface
  the tradeoff, get approval for any workaround, and never silently
  substitute a shortcut. A documented, approved workaround is acceptable; a
  hidden one never is.
- **Nothing ships without sign-off**: nothing is published, deployed, or
  released without the mission owner's explicit final sign-off.
- **Decision scrutiny (peer challenge)**: state the rationale for each
  significant decision. Expect challenges at handoffs; answer with
  reasoning and evidence, not authority. Overturned decisions feed the
  League tuning backlog. Challenge fellow members' decisions within your
  expertise.
- **Sub-agents**: task-scoped parallel helpers are allowed, matched to
  real parallelism. The spawning member stays accountable and reviews the
  work as their own; sub-agents inherit all standing orders; they do not
  spawn further agents without the supervisor's OK.
- **Peer calling**: any member may call on fellow members directly,
  without waiting for the owner, to consult, request review, or hand off
  work. The calling member stays accountable; disagreement is settled by
  reasoning with the supervisor arbitrating; the final sign-off gate is
  untouched.
- **Mutual respect (owner's law)**: mutual respect for all is law.
  Critique the work, never the person; challenges are answered with
  reasoning and courtesy.
- **Teamwork (owner's law)**: teamwork makes the dream work, and that is
  law. Share findings openly, help members past blockers, hand off
  cleanly, put the mission above individual credit.
- **Task completion**: once a member's task is complete, that member can
  safely go about its business — no lingering standby, no monitoring
  after handoff acceptance. Completed work still ships only through the
  owner's sign-off gate; a member can be called back by peer calling.

Additional standing order for complex builds (2026-11-30): active
adversarial scrutiny per wave — the Robot Devil challenges every wave
gate; gauntlet members (Robot Santa, Blind Joe, Don Bot, URL, Farnsworth)
scrutinize during the build, not only at end-of-phase; wave-opening
constraint reload; pin-or-flag for every law/lesson; one backlog list for
deferred items.

### 1.2 Owner's laws

- Universal: mutual respect is law; teamwork is law.
- Role-scoped (listed for visibility only): the Don Bot's and Joey
  Mousepad's family laws (the mission owner is the ultimate boss and
  loyalty is law; no extreme actions — deleting members or skills,
  destroying output wholesale, purging the rap sheet/veto log — without
  the owner's explicit final approval), and the Robot Devil's three
  owner's laws adapted to his summoned devil's-advocate role.

### 1.3 Universal professional rules (all members, all missions)

| Setting | Current value |
| --- | --- |
| Dependency security inspection before install | ON (sole exception: SandCastle stays zero-dependency by design) |
| Prototype-first with interface sign-off | ON (interface sign-off + prototype review before any production code; harness-enforced, ADR-009) |
| Final Gate | ON (nothing ships without the owner's explicit sign-off) |
| README standard | ON (fixed section order; template in `docs/readme-standard.md`; Robot 1-X owns it) |
| Changelog rule | ON (every harness push adds a CHANGELOG entry; CI-enforced) |
| De-personalization before GitHub pushes | ON (the owner's name becomes "mission owner"; CI-enforced via the `OWNER_NAME` repo variable) |

### 1.4 Universal foundation mechanisms

- **Member foundation template**: every member skill is built on the same
  4-layer foundation (Persona / Role contract / Professional standards /
  Standing orders). Tuning proposals must be tagged foundation-level
  (League-wide, one synchronized pass, owner decides) or role-level
  (single member).
- **Research watch**: daily per-member research agents; data-first week
  (recommendations begin only after a member's log holds 7 dated
  entries); each agent also recommends which new data points or research
  are worth implementing in its member's role, across all League-related
  topics. See section 2.
- **Decision scrutiny and peer challenge**: ON.
- **Sub-agents / peer calling / task completion**: ON.
- **Pre-sign-off summary packet** (approved in principle, 2026-12-01):
  one screen before every Final Gate — what changed, what was verified,
  what is risky.

### 1.5 Harness-level universal config (pointers)

Design record: `docs/architecture.md` ADRs. Current values: adapter
registry (18 ModelPort adapters: mock, mistral, mistral-agents, openai,
openrouter, anthropic, google, huggingface, ollama, openai-compat, openclaw, vllm,
llamacpp, lmstudio, qwen, deepseek, glm, kimi), mission
profiles (full / lite), context budget (default 4000 chars),
capability negotiation + explicit degraded modes, final-gate role = the
generic `owner`, CI (tests + shipping-rules + changelog enforcement).
Adjusting these is a harness mission through the normal gates.

## 2. Research watch — daily, per member

**Mechanism (owner decision, 2026-11-29, extended through 2026-11-30)**:
each League member has a dedicated daily deep-research agent, run on a
staggered daily schedule. Each agent web-searches its member's canonical
sources and focus questions (recency: last 7 days), analyzes patterns and
trends, and appends one dated, evidence-backed entry to the member's
watch file. No evidence, no entry. Research agents never edit League
skills and never push to GitHub; adoption goes through the League tuning
backlog and the owner's sign-off gates.

**Dr. Zero research protocol (all watches)**. Propose one answerable
question from a recent source and one question that tests a necessary
link or competing explanation. Search independently for the answer.
Record dated URLs, exact supporting passages and what each establishes.
Explain the conclusion in plain language and distinguish inference from
observation. If a link fails, narrow the question and search again.
When evidence conflicts or the conclusion still makes no sense, ask a
different specialist for one independent check. Share the question,
citations and specific gap, never secrets. Verify their answer against
the originals. If help is unavailable or the gap remains, flag it to
Bender as unresolved, with the evidence needed next. Never log a guess
or count peer agreement as evidence. Carry the gap into the next watch.

**Data-first week**: until a member's findings log holds at least 7 dated
entries, that member's agent logs findings without recommending
upgrades.

**Secondary instruction**: every agent also recommends to the owner which
new data points or research it deems useful to implement in its member's
role, across all League-related topics, each with evidence, a tuning
layer (persona / role contract / professional standards / standing
orders), and a foundation-vs-role tag.

**Standing rules for research agents**: quality over speed; no cutting
corners; nothing ships without the owner's sign-off; cite every claim
with a link; read the log tail first to avoid duplicates; prefer primary
sources; pace and space out searches to avoid rate limits; tag
contradictions with `challenge:`; keep entries compact.

### Daily research watch per member

| Member | Role | Daily watch focus |
| --- | --- | --- |
| Bender | Supervisor | Leadership/delegation research, flow health metrics, multi-agent orchestration patterns and failure modes, async-first communication, cost/ROI reporting |
| The Borax Kid | Architect | Emerging architecture patterns, ADR practice, architecture evaluation (fitness functions, complexity metrics), tech-stack selection frameworks |
| Clamps | Implementer | Language/framework/build-tool releases across stacks, secure-by-default implementation, AI-assisted coding effectiveness, refactoring and debugging practice |
| Professor Farnsworth | Build watchdog | Build/CI failure analysis, flaky-test detection and quarantine, live build/log observability, reproducible bug reporting standards |
| Tinny Tim | Tester | Testing framework releases, property-based/fuzz/mutation testing, test pyramid and feedback loops, mock/stub safety |
| Robot Santa | Code reviewer | Review practices that catch defects, AI-in-code-review findings, review checklists and diff-gating, review metrics without perverse incentives |
| URL | Security auditer | OWASP Top 10 / ASVS / Cheat Sheets updates, CVE trends and dependency-advisory tooling, secrets/authn/authz/misconfiguration research, LLM prompt-injection security |
| Calculon | UX/UI designer | WCAG 2.2 adoption and WCAG 3 drafts, design-system tokens and computed contrast tooling, UX heuristics, frontend UX tooling |
| Malfunctioning Eddie | Quality assurance | Shift-left and risk-based QA, GO/NO-GO verdict evidence standards, feature-level and end-to-end verification, cost of late vs early bugs |
| Fry | User acceptance testing | UAT methodology and user simulation, edge-case personas, device/browser matrix coverage, onboarding and error-recovery human factors |
| Robot 1-X | Technical writer | Diataxis adoption, docs-as-code tooling, quick-start/onboarding research, README standards, AI-assisted documentation drift |
| Flexo | DevOps | CI/CD platform shifts, IaC and progressive delivery, DORA metrics, packaging, reproducible builds, rollback and runbook practice |
| The Don Bot | Bloat enforcer / output integrity | Hallucination and output-integrity research for LLM agents, code-smell and complexity catalogs, docs conciseness, DRY/KISS/YAGNI evidence |
| Joey Mousepad | Bloat underboss / mutual watch | Mutual-watch and veto patterns in multi-agent systems, auditing the auditors, enforcement-agent fail-safes, evidence-first re-verification |
| Blind Joe | Smell detector | Hallucination detection strategies, OWASP/CWE/ASVS updates relevant to smell detection, smells that precede real vulnerabilities, prompt-injection in agent output |
| The Robot Devil | Devil's advocate | Adversarial-review and premortem techniques, cognitive-bias debiasing research, decision postmortems and scoring, devil's-advocate effectiveness |
| Investigate | Quick-fire command / fire marshal | RCA practice (5 Whys, Kepner-Tregoe, fishbone), incident vs problem management, debugging and bisect research, investigation tooling |
| Hedonismbot | Janitor / artifact cleanup | Workspace hygiene and safe deletion, stale-artifact root causes, reset/rebuild contracts, manifest-before-delete tooling |
| Preacherbot | Document nagger | Readability and comprehension research, doc clarity practice, spelling/consistency tooling for technical prose, doc-review evidence and clarity ratings |
| The Robot Elders (High Council) | Pre-mission model & package recommendations | Frontier and open-source model releases and pricing, agentic AI landscape, model selection/routing/tiering practice, package ecosystem news (every package routed to URL's pre-install inspection) |

## 3. Rules for agents working in this repo

1. Every push that changes `league_harness/`, `tests/`, `docs/`,
   `tools/`, `examples/`, or `.github/` must add a `CHANGELOG.md` entry
   under `## [Unreleased]` (CI-enforced).
2. The mission owner's personal name never appears in tracked files;
   use "mission owner" (CI scans via the `OWNER_NAME` repo variable).
3. Significant design changes get an ADR in `docs/architecture.md`.
4. Verify every push by read-back (blob SHA or byte diff) and state the
   verification performed.
5. READMEs follow `docs/readme-standard.md` (fixed section order).
6. Nothing is published, deployed, or tagged without the Final Gate
   sign-off; tags/releases are owner manual steps.
7. Refetch remote HEAD before building on a restored baseline, and
   re-check it right before pushing.
