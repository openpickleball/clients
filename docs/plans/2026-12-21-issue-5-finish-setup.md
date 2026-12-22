# Plan: Finish the setup after the first client release (issue #5)

Risk tier: Low. Wording in Markdown and one workflow comment, in two repositories. No code or workflow behavior changes, and every claim can be checked at its source.

Domain skills: humanizer: invoke (public prose). All others (Django, API, frontend, mobile, email, payments): not applicable, because no code changes.

## Facts checked on 2026-12-21

- PyPI serves `openpickleball-client` 0.2.0, with `brad.stricherz` as its only owner. npm serves `@openpickleball/client` 0.2.0, with one maintainer listed. npm's 0.0.0 is deprecated.
- The active `main` ruleset of this repository requires all ten checks, with an empty bypass list.
- Brad confirmed on 2026-12-21 that the npm package is set to "Require two-factor authentication and disallow tokens".
- Brad decided on 2026-12-21 that the account recovery table lists both assets with a second person "Pending".

## Acceptance criteria

1. `README.md`, "Versions", says both packages are published, links to both registry pages, and no longer says to build them until then.
2. `CONTRIBUTING.md`, "Releases", describes the registry setup as done, and still links to the backend's runbook.
3. `CONTRIBUTING.md` and the comment in `.github/workflows/pull-request.yml` say the checks are required on `main`, not "meant to be".
4. In `openpickleball/.github`, the `clients` row of `CONTRIBUTING.md` no longer says "nothing published yet".
5. In `openpickleball/.github`, the account recovery table in `GOVERNANCE.md` lists the npm organization and the PyPI project, each with "Primary owner" and "Pending".
6. Nothing else changes. No em dashes or emojis are added, and every added link works.

Not in this change: inviting a second owner. That checkbox on the issue stays open.

## Files that change

- Here: `README.md`, `CONTRIBUTING.md`, `.github/workflows/pull-request.yml`, and this plan.
- In `openpickleball/.github` (worktree `/.claude/worktrees/clients-issue-5-first-release` of its checkout, branch `clients-issue-5-first-release`): `CONTRIBUTING.md` and `GOVERNANCE.md`.

## Order of work

1. `README.md`, "Versions". Replace the whole paragraph with:

   > A client has the same version as the OPEN API release it was built from. Both packages are published, on [PyPI](https://pypi.org/project/openpickleball-client/) and [npm](https://www.npmjs.com/package/@openpickleball/client). To build them yourself, see [CONTRIBUTING.md](CONTRIBUTING.md).

2. `CONTRIBUTING.md`, "Releases". Replace the paragraph that starts "**Before the first release,**" with:

   > **The registries are set up.** The owner did it for the first release, 0.2.0: the `release` environment, and a trusted publisher on PyPI and on npm. The backend's [runbook](https://github.com/openpickleball/backend/blob/main/docs/runbooks/partner-client-publishing-setup.md) lists every setting, in case a publisher has to be added again.

3. `CONTRIBUTING.md`, last paragraph: "are meant to be required on `main`" becomes "are required on `main`".
4. `.github/workflows/pull-request.yml`: in the comment above `jobs:`, "meant to be required on main" becomes "required on main". Rewrap the comment only.
5. `openpickleball/.github`, `CONTRIBUTING.md`: the row's first cell becomes `` `clients` ``.
6. `openpickleball/.github`, `GOVERNANCE.md`: add after the "Email for openpb.org" row:

   ```markdown
   | npm organization `openpickleball` | Primary owner | Pending |
   | PyPI project `openpickleball-client` | Primary owner | Pending |
   ```

## Risks

- A sentence could claim more than is true. Each one above rests on a fact in this plan.
- Two open pull requests in `openpickleball/.github` (#45 and #47) also edit `GOVERNANCE.md`. Neither touches this table.

## Proof

- Criteria 1 to 5: the diff in both repositories. No new automated test: a test that pins prose would only repeat it.
- Before the change, `grep -rnE "are first published|meant to be|Before the first release" README.md CONTRIBUTING.md .github` finds four lines. After it, none.
- Criterion 6: request each added link.
- This repository's gate, with actionlint for the workflow comment, and the other repository's script tests.
- Live drive: skipped. No running behavior changes.
- Sandbox test: with the unchanged command it fails in the evening in US time zones, on `main`'s own code. The Python README's example and the test then submit the same match. Brad decided on 2026-12-21 to accept the run with `TZ=UTC`, which passes. The bug gets its own issue.
- The local `gh` (2.45) has no `attestation` command, so the signature of the downloaded `openapi.json` was not checked locally. CI checks it.
