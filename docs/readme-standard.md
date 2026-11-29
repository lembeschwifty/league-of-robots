# README Standard

Every piece of software deployed with the League of Robots harness or
skills drafts its README with this standard. It was adopted at the mission
owner's request (Nov 2026) and distilled by Robot 1-X from the
document-review techniques that worked across the deployed repos: the
SandCastle human-readable rewrite (task-oriented headings, plain-language
explanations, front-loaded answer, facts unchanged, read-back
verification), the Mr Meeseeks Box plain-prose rule (human-readable by
default; machine-readable output keeps a human explanation alongside), the
ImaPort public-README lessons (product-neutral, no roadmap promises, honest
limitations up front), and Diataxis (one job per section).

## Required section order

```markdown
# <Project Name>

**In one sentence:** <what it is and what it does, in one plain sentence.>

<One short paragraph: who it is for and why it exists.>
<Optional: logo / badges, each with full alt text.>

## What it does
- **<Verb-first capability>**: <plain-language explanation.>

## Requirements
<Prerequisites, honest and short. "Nothing else; there are no packages
to install" is a valid and good entry.>

## Quick start
<The shortest path to a first success: numbered steps or one copy-pasteable
command block. Every command must be tested before it is documented.>

## Usage
### <Task-oriented heading, one per command or feature ("Convert an
image", never "Conversion module")>
<Explanation plus a tested, copy-pasteable example.>

## Configuration
<Only if the tool has a config/spec file. List the keys a user actually
touches; say that unknown keys are rejected, if they are.>

## Known limitations
<Honest, up front, stated as trade-offs rather than apologies. Never
promise parity the tool cannot deliver.>

## Troubleshooting
**"<The exact symptom the user sees>"** — <cause and fix, one entry per
symptom.>

## For developers
<How to run the test suite (with the expected count); where the decision
record / architecture doc lives.>

## Security note
<Only when the tool handles untrusted input, secrets, or network access:
what is and is not protected.>

## License
MIT — see [LICENSE](LICENSE).

---
*Documentation owner: <role, or "the mission owner">. Last verified against
<version> (<evidence, e.g. 91/91 tests passing; every command example
executed>) on <date>. Feedback: open an issue in this repository.*
```

Sections that do not apply are omitted (never left as empty headings), and
projects may add sections (e.g. Third-Party Notices, Privacy & Security,
Example output) between the fixed anchors, but the anchor order above is the
standard.

## Writing rules

1. **Human-readable by default.** Plain sentences over cryptic codes; story
   and outcome over raw logs. Dense spec-tables only where the audience
   needs them; machine-readable output keeps a human explanation alongside.
2. **Front-load the answer.** One-sentence pitch and quick start before any
   detail; the technical reference goes below the plain-language part.
3. **Task-oriented headings.** Name the user's job, not the module.
4. **Every example is tested (or executed) before it is documented.** Stale
   examples are defects. The maintenance footer records the verification.
5. **Honest limitations up front.** State impossibilities instead of
   routing around them; scope honestly rather than promising parity.
6. **Troubleshooting is Q&A**, phrased as the symptom the user sees.
7. **No owner names in repo files** (de-personalization standing rule):
   "the mission owner", never a person's name.
8. **Public repos stay product-neutral.** Keep the README about the
   product, not the team that built it; park roadmaps in the team's
   records, never in a public README (roadmap text reads like a promise).
9. **A docs pass never changes facts.** Wording and grammar only; factual
   corrections need evidence and are verified by read-back after the push.
10. **Plain active voice, consistent punctuation** (one dash style per
    file, Oxford comma, consistent capitalization in tables and lists).
11. **Images and diagrams carry full alt text** describing what they show.
12. **A repo with a CHANGELOG gets an entry** for every README change
    (Keep a Changelog, under Unreleased between releases).

Robot 1-X owns this template. When a future document review improves it,
update this file in the same push as the change that prompted it.
