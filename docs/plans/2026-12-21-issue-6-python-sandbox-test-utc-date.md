# Plan: Python sandbox test fails when the local date is behind UTC (issue #6)

Risk tier: Low. Two literals and their comments in two test files. No published code, README, or workflow changes.

Domain skills: superpowers:test-driven-development: invoke. All others (Django, API, frontend, mobile, email, payments, humanizer): not applicable, because only test data changes.

## Cause

The platform refuses a match with the same two teams, date played, and game scores as an earlier one (`match_fingerprint` in the backend's `apps/matches/services.py`, v0.2.0). The README's example and the test's `match()` send the same players and the same score, 11-7. Only the dates keep them apart, and the dates come from clocks read in different ways:

- The Python README uses yesterday's local date, and the test the UTC date two days ago. West of UTC, in the evening, both are the same day.
- Both languages, in any time zone: if UTC midnight passes between the README test and `match()`, yesterday from before midnight is two days ago after it.

So the fix is the score, not the date. The same teams and date with another score is a near duplicate, which the platform records with a 201. A UTC date in the README would fix only the first case, and would change a published example that is right for its reader: a match is dated where it was played.

## Acceptance criteria

1. `python -m sandbox.run test` passes, without `TZ=UTC`, while the local date is behind the UTC date.
2. `match()` in `sandbox/test_python_package.py` sends a score that no README example sends, so its date no longer matters. A comment says why.
3. `match()` in `sandbox/package.test.ts` does the same, with the same score. CONTRIBUTING.md asks for the same tests in both languages, and the midnight case is in both.
4. The READMEs, `sandbox/run.py`, and the workflows do not change.

## Files that change

- `sandbox/test_python_package.py`
- `sandbox/package.test.ts`
- This plan.

## Order of work

1. In `sandbox/test_python_package.py`, `match()`: `GameScoreIn(team_a=11, team_b=7)` becomes `GameScoreIn(team_a=11, team_b=5)`. Above it, the comment: `# Not the README's score: with the same date it would be the same match.`
2. In `sandbox/package.test.ts`, `match()`: `games: [{ team_a: 11, team_b: 7 }]` becomes `games: [{ team_a: 11, team_b: 5 }]`, with the same comment, as `//`.

## Risks

- A near duplicate could be answered with something other than 201. The backend's code says it is saved and flagged, and the live drive below shows it.
- Someone could later give a README example the score 11-5. The comment warns only a reader of the test.

## Proof

- The existing `test_submits_a_match_once` is the test for the defect. No new test: it already fails for the reported reason. The fix is in its input, so there is no frozen test.
- Red, on `origin/main` (990fa56), 2026-12-21 18:40 CST, 00:40 UTC on the 22nd: `uv run python -m sandbox.run test --commit dc1670b9a0327cf0dbfb50b48cbe5aff02116d7b` gives `1 failed, 13 passed, 1 skipped`, in `test_submits_a_match_once`, with `409 duplicate_match`.
- Criterion 1: the same command after the fix, while the two dates still differ (18:00 to midnight CST, or with a `TZ` that is behind).
- Criteria 2 and 3, for any date: on a started sandbox, in scratch copies of the test files only, date `match()` one day ago in UTC and run with `TZ=UTC`, so it always has the README's date. With 7 the submit test fails with 409, with 5 it passes, in both languages.
- The checks in CONTRIBUTING.md.
