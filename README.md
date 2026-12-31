
# League of Robots — Agent Harness

<p align="center"><img src="docs/IMG_9736.webp" alt="League of Robots logo" width="320"></p>

**One sentence:** a free Python program that turns one big AI task into a relay race across a team of AI specialists, checks their work at every step, and never finishes without asking you for a final OK.

It was built for people who want AI to do more of the work, but want quality checks and a human decision at the end — not a one-shot answer you have to trust.

## What it does

You describe a task in a small text file, called a "mission". The program hands that task to a team of AI specialists, one step at a time. Each step is a different job: one member plans, one builds, one tests, one reviews, one checks security, and so on. Between the steps sit **quality gates**. A gate has two options: pass the work along, or send it back to the right member to be fixed.

> **What is a quality gate?**
> A checkpoint between two steps. When work reaches a gate, the program checks a specific thing — did the tests pass, did the reviewer say GO, is the code secure? If the check passes, the work moves on to the next step. If it fails, the work goes **back** to the member whose job it is to fix that kind of problem, with notes on what's wrong. After a set number of retries, the run stops loudly instead of continuing with broken work. There are four kinds of checks (informational, flags like "tests passed", verdicts like "GO", and the human gate at the end), listed under "For developers" below.

The whole run is written down as you go, in a folder you can open and read. And at the very end, the program stops and waits for **you** to type `APPROVE`. No approval, nothing ships.

Why people use it:

1. **Nothing ships without your typed `APPROVE`.** Every run ends at a human gate. A blocked release leaves nothing deployed.
2. **Failed work goes back, not forward.** When a check fails, the work bounces to the right specialist with notes on what's wrong. After a set number of retries, the run stops loudly instead of shipping something broken.
3. **You get a full paper trail.** Every step's record (including retries), every big decision with its reasons, every time members challenged each other's choices — plus a final debrief reporting *measured* cost, not estimates.
4. **Free to try, nothing to install.** It uses only Python's built-in tools. The offline demo mode runs the whole pipeline with zero accounts and zero keys before you ever spend a cent.
5. **No vendor lock-in.** The same team runs on 11 AI backends, including free local models (Ollama, vLLM, llama.cpp). Keys live in environment variables, never in files.
6. **Prototype first.** It asks you to approve the plan and review a small prototype *before* any real code is written.
7. **Costs stay visible and bounded.** Token use is metered per step. A `lite` profile handles small jobs, and `--resume` continues a blocked run without paying twice for steps that already passed.
8. **It verifies itself.** A 376-test suite runs automatically on every push and pull request, and that same automation mechanically enforces the project's own rules (changelog updates, no personal names in the repo).

<details>
<summary><strong>Show the mission flow diagram</strong></summary>

<p align="center"><img src="docs/mission-flow.svg" alt="Mission flow diagram: you describe a task; the team plans it and builds a prototype; you approve it; the team builds the full work; testers, reviewers, and a security check pass or bounce it; a final human gate ends in your typed APPROVE and a written mission report — anything else blocks the run and nothing ships." width="640"></p>

</details>

Prefer clicking through it? The [interactive mission-flow walkthrough](https://lembeschwifty.github.io/league-of-robots/#walkthrough) on the deep-dive site lets you follow the path yourself. Node colors, always paired with labels: **blue = team work** · **amber = your decision** · **green = quality checks** · **teal = done** · **red = blocked**.

**If any check fails, the work goes back to be fixed, not forward to be shipped — and the release gate is always a person: you.**

## Requirements

- Python 3.11 or newer (CI verifies 3.11, 3.12, 3.13; 3.10 works but is past end-of-life).
- That's it. There is nothing to install and no account to create.

## Quick start (tested)

Open a terminal in this folder and run:

```bash
# Watch a full run, offline, no accounts or keys needed
python -m league_harness.cli run examples/missions/example-mission.json --adapter mock

# Use your own task: copy that file, change "description", run it again
```

During the run, the program pauses at the final gate. Type `APPROVE` to finish, or anything else to stop.

## Using it

**Every run** prints one friendly status line per step, then stops at the final gate. After your sign-off, the debrief step writes the post-run record: what happened end to end, which issues were found and solved, the total cost, and recommendations. The High Council then closes the mission with a brief on which models and packages to use next time.

**Your own task:** copy `examples/missions/example-mission.json`, change `"description"`, and run it again. Run `validate` first to check the file before you run it.

**Small jobs:** use the `lite` profile — a smaller team bench for small tasks.

**A blocked run:** `--resume` continues it without repeating steps that already passed.

**Real work runs on Claude by default.** A mission that names no model runs on Claude (`claude-opus-5-6`). It needs an API key from the [Claude Console](https://platform.claude.com/keys/api-keys), which bills per use, separately from a Claude subscription:

```bash
export ANTHROPIC_API_KEY=your-key-here
python -m league_harness.cli run examples/missions/example-mission.json
```

Without a key the run stops before the first step and says so. It never falls back to demo answers. The first line of each run names the model. To use another provider, add `--adapter <name>`, or set `LEAGUE_ADAPTER` to change the default on your computer (`LEAGUE_ADAPTER=mock` for demo mode).

The program deliberately spaces out its API calls and waits politely when the service asks it to slow down. Optional settings: `ANTHROPIC_MODEL` (for example `claude-sonnet-5-6`, at half the price) and `ANTHROPIC_BASE_URL`.

**It works with many AI providers.** The same team runs on 18 backends — you switch with one flag (`--adapter <name>`) and never change your mission file. Full configuration for each is on the [GitHub Pages site](https://lembeschwifty.github.io/league-of-robots/#adapters):

| Adapter flag | Provider | Environment variables (model is optional; each has a sensible default) | What you need |
|---|---|---|---|
| `mock` | Offline demo mode | none | Nothing. No key, no account, no network. |
| `mistral` | Mistral AI | `MISTRAL_API_KEY` (required) · `MISTRAL_MODEL` · `MISTRAL_BASE_URL` | A Mistral API key, from console.mistral.ai |
| `mistral-agents` | Mistral Agents API (agents with tools/connectors — the surface of the official `mistralai` SDK's `client.agents.complete()`) | `MISTRAL_API_KEY` (required) · `MISTRAL_AGENT_ID` (required) · `MISTRAL_BASE_URL` | A Mistral API key plus an agent id, from console.mistral.ai |
| `anthropic` | Anthropic (Claude), the default | `ANTHROPIC_API_KEY` (required) · `ANTHROPIC_MODEL` · `ANTHROPIC_BASE_URL` | An Anthropic API key, from the Claude Console |
| `openai` | OpenAI (GPT) | `OPENAI_API_KEY` (required) · `OPENAI_GPT_MODEL` · `OPENAI_API_URL` | An OpenAI API key |
| `openrouter` | OpenRouter: one key for models of many providers | `OPENROUTER_API_KEY` (required) · `OPENROUTER_MODEL` (required) · `OPENROUTER_BASE_URL` | An OpenRouter key with credit |
| `google` | Google (Gemini) | `GEMINI_API_KEY` (required) · `GOOGLE_MODEL` · `GOOGLE_BASE_URL` | A Google Gemini API key |
| `huggingface` | Hugging Face Inference Providers (open-weight models — the endpoint `huggingface_hub`'s `InferenceClient` and smolagents use) | `HF_TOKEN` (required) · `HF_MODEL` · `HF_BASE_URL` | An HF token (free tier works); models are Hub ids like `Qwen/Qwen3-32B` |
| `openai-compat` | Any OpenAI-compatible endpoint: OpenAI, vLLM, llama.cpp, LM Studio, OpenRouter | `OPENAI_BASE_URL` (required) · `OPENAI_API_KEY` (only for remote endpoints) · `OPENAI_MODEL` | The endpoint's base URL; its key if it needs one |
| `ollama` | Ollama (free local models) | `OLLAMA_MODEL` (required) · `OLLAMA_URL` (defaults to `http://localhost:11434`) | Ollama running on your machine. No key, no cost. |
| `openclaw` | An OpenClaw instance's local gateway | `OPENCLAW_URL` (defaults to `http://localhost:18789/v1`) · `OPENCLAW_TOKEN` (only if your gateway uses auth) | A running OpenClaw gateway, loopback-only |
| `vllm` | vLLM local server (open-weight models) | `VLLM_MODEL` (required) · `VLLM_URL` (defaults to `http://localhost:8000/v1`) | `vllm serve <model>` running locally. No key, no cost. |
| `llamacpp` | llama.cpp local server (open-weight models) | `LLAMACPP_MODEL` (required) · `LLAMACPP_URL` (defaults to `http://localhost:8080/v1`) | `llama-server` running locally. No key, no cost. |
| `lmstudio` | LM Studio local server (open-weight models) | `LMSTUDIO_MODEL` (required) · `LMSTUDIO_URL` (defaults to `http://localhost:1234/v1`) | LM Studio serving a model locally. No key, no cost. |
| `qwen` | Qwen (Alibaba) | `QWEN_API_KEY` (required) · `QWEN_MODEL` · `QWEN_BASE_URL` | A DashScope-compatible Qwen API key |
| `deepseek` | DeepSeek | `DEEPSEEK_API_KEY` (required) · `DEEPSEEK_MODEL` · `DEEPSEEK_BASE_URL` | A DeepSeek API key |
| `glm` | GLM (Z.ai / Zhipu) | `GLM_API_KEY` (required) · `GLM_MODEL` · `GLM_BASE_URL` | A GLM API key |
| `kimi` | Kimi / Moonshot | `KIMI_API_KEY` (required) · `KIMI_MODEL` · `KIMI_BASE_URL` | A Moonshot API key |

That includes free local models: with Ollama, vLLM, llama.cpp or LM Studio (all named adapters), the whole team runs on your own machine at no cost, with no data leaving it.

If you don't set a model variable, each provider falls back to a sensible default: `mistral-large-latest`, `claude-opus-5-6`, `gemini-4-hydrogen`, `Qwen/Qwen3-32B` (Hugging Face), `qwen-max`, `deepseek-v4-pro`, `gpt-6.2-sol`, `glm-5.3-flash`, or `kimi-k3`. For Ollama, vLLM, llama.cpp and LM Studio you must tell it which local model is served (`OLLAMA_MODEL`, `VLLM_MODEL`, `LLAMACPP_MODEL`, `LMSTUDIO_MODEL`, or the mission's `model` field); OpenRouter needs `OPENROUTER_MODEL` or that field too; for `mistral-agents` you must set the agent id (`MISTRAL_AGENT_ID`, or the mission's `model` field). Keys are read from environment variables only — never paste a token into a mission file or a chat.

**If an account runs out of credit, the work goes on.** Mistral takes over the step, and DeepSeek if Mistral fails too. This covers the robots' own work and the design reviewers below. Each backup needs its own key (`MISTRAL_API_KEY`, `DEEPSEEK_API_KEY`); without one it is skipped. The run names the backups when it starts, and your next sign-off says who did what and why. The mission's own model takes over again as soon as it has credit. Choose others with `"backups": [{"adapter": "google"}]` in the mission, or none with `"backups": []`.

**Several models can work on the design together.** Add a `design_panel` to a mission, and models from other providers review the design and the prototype before you see them:

```json
"design_panel": {
  "reviewers": [
    {"adapter": "openai"},
    {"adapter": "mistral"},
    {"adapter": "deepseek"},
    {"adapter": "google"}
  ]
}
```

The robot writes a draft. Each reviewer reads it without seeing the other reviews. The robot then accepts or declines every finding, with a reason, and delivers the final version. You read the reviews in `stages.jsonl`, the answers in `challenges.md`, and what the reviewers found unclear about the harness itself in `harness-notes.md`. Each reviewer needs its own key and is billed by its provider.

Try it without keys:

```bash
python -m league_harness.cli run examples/missions/design-panel-mission.json --adapter mock --auto-approve
```

**Watch the robots talk.** With `--chat`, the robots ask and answer each other between steps, and what they say reaches every later step. To watch it live in Discord:

1. In your Discord server, open the channel's settings (Edit Channel), then Integrations > Webhooks > New Webhook, and copy its address. Use a private channel if the mission is private: the robots' messages go to Discord.
2. In the terminal where you run missions, type this, paste the address, and press Enter. Nothing shows while you paste. The address works like a password, so keep it out of chats and files.

```bash
read -rs LEAGUE_DISCORD_WEBHOOK && export LEAGUE_DISCORD_WEBHOOK
```

3. Try it with the free demo, then add `--chat` to a real mission:

```bash
python -m league_harness.cli run examples/missions/example-mission.json --adapter mock --chat
```

Each robot posts under its own name. You watch in Discord and still sign off in the terminal; nothing written in Discord reaches the robots. Without the address, the chat is only saved as `chat.jsonl` in the run folder. Each answer is an extra model call, at most 3 per step (`"chat_replies"` in the mission file, 0 to 10). `"chat_model"` lets a cheaper model write the answers, and `"chat": true` turns chat on for that mission.

**Give topics their own place (optional).** When one subject needs a longer talk, a robot can open a topic for it, at most 5 per mission, using an open one first. The main channel is for general talk. Forum channels (Discord asks you to enable Community on the server first) each have one purpose, which you write in the mission file, together with the one forum its topics belong in:

```json
"chat_forums": {
  "research": {
    "purpose": "Findings from the daily research, and nothing else.",
    "post": {"text": "the text of your post in that forum", "link": "right-click the post in Discord, Copy Link"}
  },
  "design": {"purpose": "How the tools look and feel."}
},
"chat_forum": "research"
```

Without `chat_forums`, a mission knows two forums, `research` and `projects`. Make one webhook in each forum, and set its address as `LEAGUE_DISCORD_FORUM_WEBHOOK_` plus the forum's name, here `LEAGUE_DISCORD_FORUM_WEBHOOK_RESEARCH` and `LEAGUE_DISCORD_FORUM_WEBHOOK_DESIGN`. Leave "require tags" off in the forum.

Subjects do not cross between forums:

- A robot cannot write in a topic before it has said, for every forum, what belongs there. With a `post`, it says so under your post.
- The mission decides the forum, never the robot, and two webhooks in one channel are refused.
- A model checks each message before it enters a forum, which is one extra call. What belongs in another forum is held back; what has no category, or is unclear, goes to the main channel. The check is a judgment and can be wrong.

**Archive what each project makes (optional).** Make a forum channel for it with its own webhook, and set the address as `LEAGUE_DISCORD_FORUM_WEBHOOK_ARTIFACTS`. In a mission with chat on, the harness then posts each step's work there as soon as the step is done: one post per project, one message per version, labelled Design, Prototype, Code, Tests, Reviews, Release or Debrief, with the files attached. A version that did not pass says so, and the next one says what it replaces. Files that seem to hold a password or key are held back; the check knows the common kinds and your own variables, not every secret. Robots cannot post in this forum, and archiving needs no model call. For a mission that already ran:

```bash
python -m league_harness.cli archive mission.json --run runs/my-mission
```

**Be mentioned when you are needed (optional).** Set `LEAGUE_DISCORD_OWNER_ID` to your Discord user ID, and the harness mentions you once when a mission waits for your sign-off or is stuck. You still sign off in the terminal.

**Give each robot its own Discord account (optional).** One program keeps the robots' own bots in your server, shown as idle, and makes no model calls. Each bot introduces itself in the attendance channel, pins that, and acknowledges your post in every forum. Reply to any message with "veto" and your reason, and Bender records and pins it; "lift veto" takes it back. Only your account number counts. Missions do not read these vetoes yet.

```bash
python -m league_harness.cli bots --channels channels.json --tokens bot-tokens.txt --check
python -m league_harness.cli bots --channels channels.json --tokens bot-tokens.txt
```

`--check` posts nothing and lists what is still missing, with an invite link for each bot. The tokens file has one `LEAGUE_DISCORD_BOT_<NAME>=token` line per robot; treat it like a password file. `league_harness/roster.py` has the names. The channels file looks like this:

```json
{
  "server": "server id",
  "owner_username": "your Discord username",
  "attendance": "attendance",
  "channels": {
    "attendance": {"channel": "channel id"},
    "research": {"purpose": "what belongs there", "owner_post": "link to your post in that forum"}
  }
}
```

The start command also waits until nothing is missing, so you can finish the setup while it runs.

A hosted service can run the bots instead of your computer: the `Dockerfile` needs no files, only variables. Put the text of the channels file in `LEAGUE_DISCORD_CHANNELS`, your account number in `LEAGUE_DISCORD_OWNER_ID` (the log tells you the number) and one token per robot. Run both, and the hosted copy stands by. It takes over about three minutes after your computer goes silent and hands back when it returns.

The mission chat cannot delete or rename anything. A webhook cannot read what you write in Discord, so when you edit your post, or reply to a robot there, change the text in the mission file too.

Discord limits how fast messages may arrive, so at the end of a run the harness can take a minute or more to post the last ones.

**The team:**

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
| `council` | The High Council (Robot Elders) | closes the mission: recommends models and packages for the next one, installs nothing |
| `owner` | You | the final gate: your typed APPROVE |

Fry walks end-to-end journeys as a standard user and as edge-case users (first-timers, unusual input, empty states, interruptions), with a pass / pass-with-concerns / fail verdict per scenario. Tinny Tim verifies the code, Eddie the features; Fry that it works for humans.

**The wider crew** (specialists called in when a mission needs them):

| Member | Their job |
|---|---|
| Professor Farnsworth | Build watchdog: watches every build, command, and test run in real time; every issue he logs carries exact reproduction steps or is labeled unconfirmed with evidence; he drafts fix options with tradeoffs, the owner decides, and he verifies the chosen fix with a re-run |
| Blind Joe | Smell and hallucination detection: an independent reviewer who catches agents talking nonsense or inventing facts, APIs, or results, and spots code that could lead to a vulnerability (OWASP Top 10, CWE, ASVS spot-checks); reports findings with evidence |
| Don Bot | Bloat and output integrity: trims bloated docs and functions, removes unnecessary complexity, and investigates hallucinated or unverifiable claims in members' output |
| Joey Mousepad | The Don Bot's second in command: veto authority over Don Bot decisions to guard against bloat or hallucination, with mutual watching and an emergency fail-safe |
| Robot Devil | Devil's advocate: challenges significant decisions, argues the opposing side, and afterwards reports how the decisions held up, with recommendations |
| Preacherbot | Documentation review: checks READMEs and docs for spelling errors, typos, readability, and comprehension ease, and rates clarity |
| Hedonismbot | Janitor: cleans up leftover artifacts from demo runs, scratch and temp files, stale working copies, and caches, with pleasure |
| Amy Wong (Planet Express) | Visual and consistency review: layout, typography, color, spacing, brand consistency, responsive behavior, cross-device and cross-browser rendering |
| Zoidberg (Planet Express) | Edge-case testing: unusual inputs, network failures, empty or oversized data, destructive actions, i18n, and everything else that can break a user experience |
| Scruffy (Planet Express) | Regression and maintenance testing: verifies reported bugs are actually fixed and stay fixed, checks that fixes broke nothing else, keeps test coverage and scripts maintained |
| Hermes Conrad (Planet Express) | Accessibility audits: WCAG 2.2, WAI-ARIA, keyboard navigation, screen-reader semantics, forms, and documented standards conformance |

The wider crew is not on the default pipeline: the supervisor (or you, by name) calls in the specialist a mission needs, and they work under the same standing orders as the core team: quality over speed, every claim backed by evidence, and nothing ships without your typed APPROVE.

**After each run:** every run writes a folder you can open and read — what every step said and did (including retries), the important choices with reasons, and where team members questioned each other's decisions. The last steps of a completed run are the debrief and the High Council's brief, and they only run after your sign-off: a blocked release has no debrief. What is in the folder, field by field, is on [the site's pipeline section](https://lembeschwifty.github.io/league-of-robots/#pipeline).

## Honest limitations

- The final gate is a person, so runs wait for you — that's the design, not a bug.
- The program coordinates and checks; it does not deploy anything itself.
- AI output quality depends on the model you connect; the offline demo mode uses mock responses and produces no real work product.
- The harness is a local command-line tool: it has no web interface in this version.

## Q&A / troubleshooting

**It stopped at a gate and printed a question.** That's the human gate. Type `APPROVE` (capital letters) to finish, or anything else to block the run.

**"mission spec invalid" (exit 2).** Run `validate` on your mission file; the error names the exact problem (missing `interfaces`, duplicate stage names, an unknown role).

**A run was blocked partway.** Re-run with `--resume`; steps that already passed are reused, not paid for again.

**API calls felt slow.** The program paces calls on purpose (1 second minimum between calls) and backs off when the service asks. That's by design.

**Want to see it fail on purpose?** The [demo runs on the site](https://lembeschwifty.github.io/league-of-robots/#demo) include one where a quality gate catches a failing test and bounces it back, step by step.

# For developers

Details for developers, below the plain-language part.

## Mission spec format

A mission is a JSON file: `name`, `description`, the required `interfaces` (`ui` and/or `cli`), and either a `stages` list or a `profile` (never both); omit both for the default pipeline. An optional `goal` is passed to every step, and `"prompts": "short"` swaps the full role prompts for shorter, cheaper ones. `"run_tests": true` runs the robots' Python tests for real, in a sealed sandbox (needs [SandCastle](https://github.com/lembeschwifty/sandcastle) on Linux, or Docker or Podman). Names are validated up front, duplicate stages and unknown roles are rejected, and every stage output is a strict JSON object. Full field list, a worked example, validation rules and the default-settings table: [mission-spec section](https://lembeschwifty.github.io/league-of-robots/#spec).

## Customizing the team

Two optional mission-spec keys shape the team itself (ADR-014). `"roles"` adds a specialist or re-prompts a built-in member, e.g. `"roles": {"data-scientist": {"prompt": "You profile data and state assumptions."}}`; the `owner` role is protected. `"extra_orders"` appends mission-specific standing orders on top of the shared base ones, never replacing them. Unknown roles fail at validation with a clean error, not mid-run. Full rules, worked example and safety boundaries: [customizing section](https://lembeschwifty.github.io/league-of-robots/#custom).

## Gate types

Four types: `always` (informational stages), `require_flag` (e.g. `tests_passed`), `require_verdict` (e.g. `GO`), and `human` (your typed `APPROVE`). A failed gate sends the findings back to the right stage and re-runs every check in between, up to `max_iterations`, then blocks; a failed gate with no bounce target blocks immediately. Full table and the field-tested lesson on gate-flag wording: [gates section](https://lembeschwifty.github.io/league-of-robots/#gates).

## Default pipeline

Fourteen stages, architect through High Council, with your typed sign-off at the interface, prototype and final gates; review and security run concurrently as one audit round. Stage-by-stage table (roles, gates, bounce targets) and the ADR notes behind the shape: [pipeline section](https://lembeschwifty.github.io/league-of-robots/#pipeline).

## Exit codes

`0` mission complete, `1` mission blocked (a gate failed, the retry budget ran out, or sign-off was not given), `2` invalid mission spec. Full table: [exit-codes section](https://lembeschwifty.github.io/league-of-robots/#exits).

## Going deeper

The full technical deep dive lives on the GitHub Pages site: **<https://lembeschwifty.github.io/league-of-robots/>** — every adapter's configuration (all 18 backends, streaming, capability negotiation), the portable prompt packs, cost controls, the complete ADR record, every test suite, and two complete demo runs you can reproduce offline with zero keys.

## Security note

`--auto-approve` skips interactive sign-off and is for CI and testing only. Nothing is ever published, deployed, or released without the owner's explicit approval. API keys are read from environment variables only and are never written to the repo or the paper trail.

## Repository map

- `docs/architecture.md` - component layout and the ADRs
- `docs/readme-standard.md` - the README standard every League-built project drafts its README with
- `docs/testing.md` - the complete testing and verification record: suites, verification history, live-run validation, CI, honest limits
- `docs/index.html` - the GitHub Pages deep dive: pipeline, adapters, prompt packs, cost controls, ADRs, tests, and the demo runs
- `docs/prompts.md` - the portable prompt packs: pack list and per-backend usage
- `prompts/` - the 20 shipped provider-agnostic role packs (cross-platform Phase 3, ADR-013)
- `.github/workflows/tests.yml` - CI: the full test suite on every push and pull request (Python 3.11/3.12/3.13)
- `docs/phases.md` - the League's mission phases, with the phase picture (`docs/phases-diagram.svg`, light and dark variants)
- `docs/session-log-2026-11-26.md` - the full record of the founding session
- `tools/make_git_repo.py` - stdlib fallback that hand-builds a valid `.git` object store where the git binary is unavailable

## License

MIT license — see [LICENSE](LICENSE).

---

*Documentation owner: Robot 1-X, League of Robots. Facts in this README are verified against the source (latest full verification 2026-11-29; the detailed record is in the deep-dive site and `docs/testing.md`). Feedback: open an issue in this repository.*