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
4. **Phase 4: QA** — All quality gates complete before any release work:
   Malfunctioning Eddie issues the go/no-go quality verdict, then Fry runs user
   acceptance testing (standard users plus edge cases, end-to-end journeys,
   per-scenario pass/fail verdicts). A UAT blocker goes back to Clamps.
5. **Phase 5: Release** — Flexo prepares the release package (reproducible
   build, CI/CD, portable deploy + rollback plan); the package awaits the
   Final Gate, the owner's explicit sign-off; then published/deployed with the
   repo pushed to GitHub.
6. **Phase 6: Post-deployment Debrief** — convened by Bender after the repo has
   been pushed to GitHub: end-to-end mission review, issues found and how they
   were solved, total cost to deploy the app (compute, services, APIs/infra,
   manual effort), and recommendations for future features and improvements.
   Lessons feed future missions. The High Council then closes the mission with
   a Council Brief: models and packages to keep or change next time.

In the harness, Phases 1-3 map to the `architect`,
`interface-signoff`, `prototype`, `prototype-review`, `implementer`, `test`,
`review` and `security` stages (the interface sign-off and prototype
review are the owner's gates between planning and building, ADR-009); Phase 4 maps to the `qa` and `uat` stages,
both gated before `release-prep`; Phase 5 maps to `release-prep` plus the
human `final-gate` (the repo push itself happens after the owner's APPROVE);
and Phase 6 is the `debrief` stage that runs after sign-off (ADR-007),
followed by `high-council` as the last step (ADR-017). Roles
that genuinely do not apply to a mission can be skipped via the mission spec
(ADR-001). Eddie always runs before Flexo, and Fry always runs after Eddie's
GO: both quality verdicts are in hand before release preparation starts.
Nothing is published, deployed, or pushed without the owner's explicit
sign-off at the Final Gate.
