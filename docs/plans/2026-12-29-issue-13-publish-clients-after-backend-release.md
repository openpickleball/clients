# Plan: Publish the clients soon after each backend release (issue #13)

Risk tier: Low. Wording in one Markdown file. No code or workflow behavior changes, and every claim can be checked at its source.

Domain skills: humanizer: invoke (public prose). All others (Django, API, frontend, mobile, email, payments): not applicable, because no code changes.

## Decisions (Brad, 2026-12-29)

- A client release starts by hand, right after the backend's GitHub release is published. No new credential, and no more frequent schedule. The daily run stays as a backup.
- A backend release that removes something partners read waits for its client before it is deployed. An urgent security or privacy fix does not wait.

## Facts checked on 2026-12-29

- For 0.3.0, the daily run started about 23.5 hours after the deploy, was ready about 5 minutes later, and waited about 10 hours for approval. The schedule is 06:17 UTC, but the last nine scheduled runs started between 12:58 and 16:34 UTC.
- In the backend, pushing the tag starts Deploy, which waits for a reviewer. The GitHub release is published after the tag, and does not need the deploy. Its own Release workflow then attaches the signed document that `release.yml` here needs (backend README, "Releases and deploys").
- Publishing the client before the deploy does not close the gap. v0.3.0 also added required fields, so each published Python client fails on the other version's answers (see Proof). "Waits for its client" therefore means that the client run is built, tested, and waiting for approval. It is approved once the deploy is live.
- PyPI has two versions. 0.2.0 is yanked (issue #12), so a rollback to v0.2.0 would need that yank undone.

## Acceptance criteria

1. `CONTRIBUTING.md`, "Releases", says how a client release follows a backend release, step by step, without depending on the daily run. It gives the command that starts it.
2. It says that a backend release that removes something partners read is not deployed until its client run waits for approval, with the exception for an urgent security or privacy fix.
3. It says never to approve a client run before the backend release is live, and why.
4. It describes the daily run as a backup. The reviewer's approval stays.
5. Nothing else changes, in workflows or code. No em dashes or emojis are added, and every added link works.

Not in this change: the matching step in the backend's README. That needs its own pull request there.

## Files that change

- `CONTRIBUTING.md`, and this plan.

## Order of work

1. "Releases", first paragraph: replace "`release.yml` looks for a new backend release once a day:" with:

   > A maintainer starts `release.yml` by hand with each backend release, as ["Follow a backend release"](#follow-a-backend-release) says. It also runs once a day, in case nobody did. Each run has five steps:

2. Replace "To release without waiting a day, start the workflow by hand from `main`. Check `dry_run` to stop after step 2:" with "Start the workflow from `main`. Check `dry_run` to stop after step 2:". The rest of that paragraph stays.
3. Add this section after the paragraph "**The registries are set up.**" and before "### When a release goes wrong":

   ````markdown
   ### Follow a backend release

   Whoever releases the backend also releases the clients, in the same sitting. Do not leave it to the daily run: GitHub can start that hours late, and it still waits for an approval.

   1. Push the backend's tag, as its [README](https://github.com/openpickleball/backend/blob/main/README.md#releases-and-deploys) says. Its Deploy run waits for approval.
   2. Publish the backend's GitHub release. Wait until its Release run has attached `openapi.json` and `openapi.sigstore.json`.
   3. Start the client release. It is ready in about five minutes, when its `publish` job waits for approval:

      ```bash
      gh workflow run release.yml --repo openpickleball/clients --ref main
      ```

   4. Read the backend release's `changelog.md`. If the release removes or renames something partners read, changes its type, or makes a required field of an answer optional, do not approve the deploy until the client run waits for approval. If the client run fails, fix that first.
   5. Approve the deploy. Once the Deploy run has succeeded, approve the client run.

   **Never approve the client run before the deploy is live.** The Python client fails when a required field is missing from an answer. A client built for a release that adds one cannot read the answers of the release before it.

   **An urgent security or privacy fix does not wait for its client.** Deploy it, start the client release as soon as the signed document is attached, and approve it once the deploy is live.

   If the deploy fails or is rolled back, check which version is live. If it is the new one and it is healthy, approve the client run. If it is the earlier one:

   - **The client run is not approved yet.** Reject it, and any daily run that asks for the same version. Start a new one with the next deploy.
   - **The client is published.** PyPI should offer only clients that can read the live version's answers. First undo the yank of any client that can, if it was yanked only because it could not. Then yank any that cannot. Do both again when the next version goes live. This is done by hand: `check` does not release a version twice. The npm client does not check an answer's fields, so leave it as it is.
   ````

## Risks

- A sentence could claim more than is true. Each one rests on a fact in this plan or in the backend's README.
- The steps depend on a person. That is the option chosen, and the daily run is the backup.
- Some minutes remain between the deploy and the client on the registries, and a partner who has pinned an old client still has to upgrade. Only the versioning promise's notice period covers that.
- The rollback advice is a rule, not a list of cases. Three review rounds each found a case that a list missed.

## Proof

- Criteria 1 to 5: the diff. No new automated test: a test that pins prose would only repeat it.
- Criterion 3, measured with the published packages. `RatingOut.from_dict` was given a made-up rating in the shape of each API version, under `uv run --no-project --with openpickleball-client==<version>`:

  | Client | v0.2.0 answer | v0.3.0 answer |
  | --- | --- | --- |
  | 0.2.0 | reads it | `KeyError: 'imported_reliability'` |
  | 0.3.0 | `KeyError: 'reliability_path'` | reads it |

- Criterion 5: request each added link, and check the anchors against the headings.
- This repository's gate.
- Live drive: skipped. No running behavior changes. The release workflow is not started, since that could ask for a real approval.
