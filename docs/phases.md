# The League of Robots: Mission Phases

The canonical phase picture for every League mission:
`docs/phases-diagram.svg` (light) and `docs/phases-diagram-dark.svg` (dark).

In short:

1. **Phase 1: Plan** — The Borax Kid (architecture) and Calculon (UX/UI, WCAG
   accessibility); the proposal is shown to the mission owner, feedback is
   re-routed by Bender, and there is a walkthrough at every milestone.
2. **Phase 2: Build** — Clamps implements; Tinny Tim tests; fix loop until green.
3. **Phase 3: Audit** — Robot Santa reviews code, URL audits security; all roles
   sign off critical bugs / deploy blockers; fix loop back to Build.
4. **Phase 4: QA + Ship** — Malfunctioning Eddie issues the go/no-go quality
   verdict; Fry runs user acceptance testing (standard users plus edge cases,
   end-to-end journeys, per-scenario pass/fail verdicts); Flexo prepares the
   release package. Then the final gate: the owner's explicit sign-off, and
   published/deployed.
5. **Phase 5: Post-deployment Debrief** — convened by Bender after every
   deployment: end-to-end mission review, issues found and how they were
   solved, total cost to deploy the app (compute, services, APIs/infra, manual
   effort), and recommendations for future features and improvements. Lessons
   feed future missions.

In the harness, Phases 1-4 map to the default pipeline stages
(`architect` through `final-gate`), and Phase 5 is the `debrief` stage that
runs after the owner's sign-off (ADR-007). Roles that genuinely do not apply
to a mission can be skipped via the mission spec (ADR-001); Eddie always runs
before Flexo, and Fry always runs after Eddie's GO and before the release
package is finalized. A UAT blocker goes back to Clamps.
