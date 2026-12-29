# Contributing to the clients

This guide adds to the [organization contributing guide](https://github.com/openpickleball/.github/blob/main/CONTRIBUTING.md). Read both.

## What is where

| Path | What it holds |
| --- | --- |
| `tools/prepare.py` | Cuts the released document down to the partner operations, for both generators. |
| `tools/operations.txt` | The partner operations the clients are known to have. The build fails when one is missing. |
| `tools/build.py` | Generates the code and builds both packages. |
| `tools/releases.py` | Decides which backend release becomes a client release. |
| `python/`, `typescript/` | The two packages: the hand-written layer, its tests, and the package's README. |
| `python/templates/` | Our changed copies of two openapi-python-client templates. |
| `sandbox/` | Starts the partner sandbox and tests the built packages on it. |
| `tests/` | Tests of `tools/`, of the workflows' shape, and of the READMEs' pilot notice. |

Generated code is never committed. `.gitignore` names the places it goes.

## Set up

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), Node 24, Docker, and [gh](https://cli.github.com/) 2.68 or newer. The workflows use the uv version that `.github/actions/uv` names, and only that file. Change it by hand, since Dependabot does not. If your uv writes another `uv.lock` than CI accepts, install that version with `uv self update <version>`.

Download the newest backend release's document and check who signed it:

```bash
tag="$(uv run --locked python -m tools.releases newest)"
gh release download "$tag" --repo openpickleball/backend --pattern openapi.json --pattern openapi.sigstore.json --clobber
gh attestation verify openapi.json --bundle openapi.sigstore.json --repo openpickleball/backend --signer-workflow openpickleball/backend/.github/workflows/release.yml --source-ref "refs/tags/$tag"
```

Then install the tools, and generate the code into the checkout, where git ignores it. Do the last step again after a change to `tools/prepare.py`, `tools/build.py`, or a template:

```bash
uv sync --locked
(cd typescript && npm ci --ignore-scripts)
uv run python -m tools.build openapi.json --in-place
```

## Check

CI runs the same checks. Run them before you open a pull request:

```bash
uv lock --check
uv run ruff check . && uv run ruff format --check .
uv run --group workflows actionlint
uv run mypy
uv run pytest
```

Run pytest on the oldest and the newest Python the package supports, such as `UV_PROJECT_ENVIRONMENT=.venv/3.11 uv run --python 3.11 pytest`.

In `typescript/`:

```bash
npm run lint
npm run typecheck
npm test
```

Then build both packages, and test what you built on a fresh sandbox of the same release:

```bash
commit="$(gh api "repos/openpickleball/backend/commits/refs/tags/$tag" --jq .sha)"
uv run python -m tools.build openapi.json --version "${tag#v}"
uv run python -m sandbox.run test --commit "$commit"
```

`tag` comes from the first block under "Set up". In a new shell, run that block again, so that the document and `tag` are of the same release. The build writes to `dist/`, which must be empty. The sandbox listens on port 18000, or on `OPEN_SANDBOX_PORT`, and the test removes it at the end. It takes about three minutes, since it waits out a real limit. `python -m sandbox.run start --commit "$commit"` starts one to try things on, and `python -m sandbox.run stop` removes it.

## Rules

- **Both languages do the same.** A change to one hand-written layer comes with the same change, and the same tests, in the other.
- **No secrets shown.** No error, log line, or printed object may hold a client secret or a token, and no local variable of the Python package's own frames that can raise: some error trackers save those. Wrap one in `Secret` where it enters. The tests look for them. The HTTP library's frames, and TypeScript's variables, can hold them, and the READMEs say so.
- **Never change another's error.** Leave the traceback, cause, and context of an error the client did not raise as they are. It can be linked to one of the platform's own. An error that can quote an answer is not passed on: raise a new one in its place, with a fixed text and no link to the first.
- **One error for each caller.** Calls that share a token request never raise the same error object.
- **Little is sent again.** One new token after a 401, and one wait after a 429, for each call. Nothing after a timeout or a server error: the platform decides.
- **Every build tool is locked.** A package that has to be built, not only downloaded, needs tools that no lock file names. The workflows forbid it (`UV_NO_BUILD`). Only the lint job builds one, actionlint, with tools from `uv.lock`.
- **The generated code is never edited.** Change the preparation step or a template.
- **No real data.** Every credential, player, and match in this repository is made up. Never test against production.
- **No copied backend code.** The backend is AGPL-3.0 and this repository is Apache-2.0.
- Plain, short sentences. No emojis and no em dashes.
- Every code file carries an `SPDX-License-Identifier: Apache-2.0` line.
- Every commit is signed off: `git commit -s`.

## Upgrade a generator

`openapi-python-client`, `openapi-typescript`, and `openapi-fetch` are pinned to one exact version. Upgrade one at a time, in a pull request of its own:

1. Change the pin, and update the lock file.
2. For openapi-python-client, compare its new `endpoint_module.py.jinja` and `endpoint_macros.py.jinja` with ours in `python/templates/`, and bring their changes over.
3. Read the difference in the generated code. The `generated-diff` job puts it in its summary and in an artifact.
4. Run every check above.

A change the partners would see needs the same care as a change to the API: the public names of the hand-written layer follow the backend's [versioning promise](https://partner.openpb.org/versioning/).

## When the backend removes an operation

A new operation needs no change here. A removed or renamed one stops the build, since a fault in `tools/prepare.py` would look the same. Check the backend's changelog, then change `tools/operations.txt` in a pull request. The `generated-diff` job does not show what goes away: it generates both sides from the same document.

## Releases

A client release has the version of the backend release it is built from. Nobody picks a number, and nobody publishes from their own computer. A maintainer starts `release.yml` by hand with each backend release, as ["Follow a backend release"](#follow-a-backend-release) says. It also runs once a day, in case nobody did. Each run has five steps:

1. `check` takes the backend's highest release. It stops when that version, or a newer one, is already released here, or when a run already waits for approval of it.
2. `packages` checks the document's attestation, builds both packages, and tests them on the sandbox.
3. `gate` makes sure only one run asks for approval. It stops when the version was released since step 1, and cancels a run that waits with an older version. Its summary shows the approver the version, the files' hashes, the number of operations with any new ones, and the changes to the partner contract.
4. `publish` waits for a reviewer of the `release` environment. It then checks both registries, and uploads the tested files to PyPI and npm. One run does this at a time.
5. `release` makes the tag and the GitHub release here, which marks the version as done.

Start the workflow from `main`. Check `dry_run` to stop after step 2: nothing is published, and nobody is asked. A run from another branch stops there too.

**The registries are set up.** The owner did it for the first release, 0.2.0: the `release` environment, and a trusted publisher on PyPI and on npm. The backend's [runbook](https://github.com/openpickleball/backend/blob/main/docs/runbooks/partner-client-publishing-setup.md) lists every setting, in case a publisher has to be added again.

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

### When a release goes wrong

- **You reject a run, or it is cancelled.** Nothing is published. The next daily run asks again, or start a new one by hand. Never rerun this one: its files may be old by then, and "Re-run failed jobs" skips `gate`. To stop it for good, fix the problem in a new backend release.
- **Only one registry has the version.** Rerun the failed jobs of that same run ("Re-run failed jobs"). It uses the same files, and skips what is already out. Never choose "Re-run all jobs" here: it would build other files. Do it within 14 days: after that, PyPI takes no more files for a version. A new run never finishes another run's version. `check` fails and says so. Finish it before a newer version goes out: after that, `publish` refuses the older one.
- **Both registries have it, but `release` failed.** Rerun the failed jobs. If the tag already points at another commit, `release` stops: find out who made the tag first. GitHub can also refuse to let a workflow tag a commit when the workflow files on `main` have changed since the run started. The owner then makes the release by hand, from the run's commit, with the files in the run's artifact: `gh release create v<version> --target <the run's commit> --title "Clients <version>" <files>`. Until that is done, every new run of that version fails.
- **A backend release has no signed document.** The run fails, and nothing is published. The next backend release goes out as usual.
- **A published version is bad.** Yank it on PyPI and deprecate it on npm. Never replace it. The fix goes out with the next backend release.
- **The daily run stopped.** GitHub turns off a scheduled workflow after 60 days with no activity in the repository. Turn it on again under Actions.

The jobs of `ci.yml`, `sign-off`, and `pull-request / check` are required on `main`. A change that renames one must also update the ruleset.
