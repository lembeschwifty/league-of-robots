# Issue log entry format

One entry per issue, appended to the mission's running issue log.

## ISSUE-<n>: <short title>

- **Severity**: blocker / major / minor
- **Status**: open / fixed-verified / retracted / **unconfirmed**
- **Found in**: <stage or command>, <timestamp>
- **Type**: code / environment / spec
- **Steps to reproduce**:
  1. <exact command or action>
  2. <input given>
  3. ...
- **Environment**: <OS, runtime, tool versions>
- **Expected**: <what should happen>
- **Actual**: <what happened, with the error text verbatim>
- **Suspected cause**: <one or two sentences>
- **Proposed options**:
  - Option A: <description> — effort: <S/M/L>, risk: <...>
  - Option B: <description> — effort: <S/M/L>, risk: <...>
- **Owner decision**: <which option, or none, and when>
- **Outcome**: <fix applied by whom, re-run result, date>

Rules: an unconfirmed issue keeps the label until reproduced. A retracted
issue stays in the log with the retraction reason — the log is a record,
not a highlight reel.
