# Plan: Say "pilot rating" in the client READMEs (issue #16)

Risk tier: Low. One paragraph in three READMEs, and a test of its text. No shipped code changes.

Domain skills: humanizer: invoke (public prose). All others (Django, API, frontend, mobile, email, payments): not applicable, because no code changes.

## Acceptance criteria

1. `README.md`, `python/README.md`, and `typescript/README.md` say "pilot rating". None says "demonstration rating".
2. Each holds the notice agreed in openpickleball/partner-docs#49, word for word: "No official OPEN rating is live. Pilot ratings are unofficial and can change. Confirmed matches sent during the pilot carry over and count toward official ratings. Sandbox matches never do."
3. Each still says to show the reliability, and not to present the rating as an official OPEN rating.
4. The `demonstration` field, and the code examples that print it, are unchanged.
5. No README names the pilot's month, which could move. No em dashes or emojis are added.

## Files that change

- `README.md` line 17, `python/README.md` line 5, `typescript/README.md` line 5: one paragraph each.
- `tests/test_readmes.py`: new.
- `CONTRIBUTING.md`, "What is where": the `tests/` row also names this test.
- This plan.

## Order of work

1. Add `tests/test_readmes.py`, with the SPDX line and a docstring, in the style of the other files in `tests/`. For each of the three READMEs, one parametrized test asserts that the notice in criterion 2 is in the file, and another that "demonstration rating" is not, in any case (`.lower()`). Name the three files, do not glob. Run it and see all six cases fail.
2. Replace the paragraph that starts "**Demonstration ratings only.**" in all three with this one, the same in each, on one line:

   > **Pilot ratings only.** No official OPEN rating is live. Pilot ratings are unofficial and can change. Confirmed matches sent during the pilot carry over and count toward official ratings. Sandbox matches never do. Every rating the API serves today is a pilot rating. Show the label "Pilot rating" and the rating's reliability beside it, and never present it as an official OPEN rating. [What the pilot means](https://partner.openpb.org/#the-pilot) says more.

3. Run the test again, then the whole gate.

## Risks

- The notice is copied from another repository, and nothing compares the two. If partner-docs changes it, someone must change it here. The test keeps the notice the same in all three, but not the rest of the paragraph.
- PyPI and npm show the new text only after the next client release. Nothing here publishes one.
- Not done: the examples print `"demo", rating.demonstration`. The issue says to keep the field, and lists only the three paragraphs.

## Proof

- Criteria 1 and 2: `tests/test_readmes.py`.
- Criteria 3 to 5: `git diff`.
- The README examples still run: the sandbox tests run them from both package READMEs.
- Live drive: not needed at this tier. The gate covers the change.

Measured on `origin/main` (60ca4f8) on 2026-12-29: `git grep -n -i "demonstration rating" origin/main -- '*README.md'` finds the three paragraphs and nothing else, so the absence test fails there for the right reason. The link's anchor, `id="the-pilot"`, is on the live page.

Red run, before any README changed (`uv run pytest tests/test_readmes.py`, paths and texts shortened):

```text
test_readmes.py:21: AssertionError: assert 'No official OPEN rating is live. Pilot ratings are ...' in '# OPEN API clients...'
test_readmes.py:26: AssertionError: assert 'demonstration rating' not in '# open api clients...'
FAILED test_the_readme_holds_the_pilot_notice[README.md]
FAILED test_the_readme_holds_the_pilot_notice[python/README.md]
FAILED test_the_readme_holds_the_pilot_notice[typescript/README.md]
FAILED test_the_readme_does_not_say_demonstration_rating[README.md]
FAILED test_the_readme_does_not_say_demonstration_rating[python/README.md]
FAILED test_the_readme_does_not_say_demonstration_rating[typescript/README.md]
6 failed in 0.03s
```
