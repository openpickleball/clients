# Plan: Update the old versions in CONTRIBUTING.md and biome.json (issue #15)

Risk tier: Low. Commands in one guide, and an editor hint in one lint config. No shipped code changes, and running the commands proves both.

Domain skills: humanizer: invoke (public prose). All others (Django, API, frontend, mobile, email, payments): not applicable, because no code changes.

## Acceptance criteria

1. Every command under "Set up" and "Check" in `CONTRIBUTING.md` works with the newest backend release (v0.3.0 today), and names no version that a later release makes wrong.
2. `npm run lint` in `typescript/` passes and prints no notice.
3. A later Biome update does not bring the notice back: `$schema` in `typescript/biome.json` names no version.
4. The mention of 0.2.0 under "Releases" in `CONTRIBUTING.md` is unchanged. Nothing else changes, and no em dashes or emojis are added.

## Files that change

- `CONTRIBUTING.md`, `typescript/biome.json`, and this plan.

## Order of work

1. `typescript/biome.json`: set `$schema` to `./node_modules/@biomejs/biome/configuration_schema.json`. The file ships in the package, so it always matches the installed version.
2. `CONTRIBUTING.md`, "Set up", first code block. Start it with the command CI uses to find the release, and use its result. `--locked` keeps this first `uv run` from rewriting `uv.lock`, and `--clobber` replaces an older document:

   ```bash
   tag="$(uv run --locked python -m tools.releases newest)"
   gh release download "$tag" --repo openpickleball/backend --pattern openapi.json --pattern openapi.sigstore.json --clobber
   gh attestation verify openapi.json --bundle openapi.sigstore.json --repo openpickleball/backend --signer-workflow openpickleball/backend/.github/workflows/release.yml --source-ref "refs/tags/$tag"
   ```

3. `CONTRIBUTING.md`, "Check", the last code block, and the start of the paragraph after it:

   ```bash
   commit="$(gh api "repos/openpickleball/backend/commits/refs/tags/$tag" --jq .sha)"
   uv run python -m tools.build openapi.json --version "${tag#v}"
   uv run python -m sandbox.run test --commit "$commit"
   ```

   Replace the sentence "`gh api ... --jq .sha` prints the commit." with: "`tag` comes from the first block under "Set up". In a new shell, run that block again, so that the document and `tag` are of the same release." In the last sentence of that paragraph, `<SHA>` becomes `"$commit"`. The rest stays.

## Risks

- A release that comes out between the two sections would make `newest` differ from the downloaded document. In the same shell, `tag` keeps the downloaded release. In a new shell, the text says to run the whole first block again, and `--clobber` replaces the old document, so both are of the same release.
- Without `npm ci`, an editor finds no schema and gives no hints. Lint needs `npm ci` anyway.
- Not changed: v0.2.0 as an example of the format in `tools/build.py`, the workflows, and the tests. It says "such as", and stays true.

## Proof

There is no unit test to write: the commands are the test.

- Criterion 1: run the changed blocks, copied from the guide, in bash. The sandbox test runs once. In zsh, run only the `tag=` and `commit=` lines and expand `"${tag#v}"`, since the rest does not depend on the shell.
- Criteria 2 and 3: `npm run lint` output, and a search of `typescript/biome.json` for a version.
- Criterion 4: `git diff`.

Measured on `origin/main` (60ca4f8) on 2026-12-29:

- `npm run lint` exits 0 and prints "The configuration schema version does not match the CLI version 2.6.12".
- `uv run python -m tools.releases newest` prints `v0.3.0`, and `gh api repos/openpickleball/backend/commits/refs/tags/v0.3.0 --jq .sha` prints `7e9f316fa469da9cfcbeab3807623c8663e985e9`.

Review finding, reproduced on 2026-12-29: `tag` could name a newer release than the document in the checkout. `gh release download` does not overwrite a file, and "Set it again in a new shell" told the reader to run only the `tag=` line. The first 12 characters of each SHA-256 are shown.

| Step | Result | `openapi.json` | `openapi.sigstore.json` |
| --- | --- | --- | --- |
| `gh release download v0.2.0 --repo openpickleball/backend --pattern openapi.json --pattern openapi.sigstore.json --clobber` | exit 0, the old documents are in place | `92db9865ec61` | `a2dab32666fe` |
| The `tag=` and download lines without `--clobber` | exit 1, "already exists", while `tag` is `v0.3.0` | `92db9865ec61` | `a2dab32666fe` |
| The whole new block, copied from the guide | the attestation check exits 0, `tag` is `v0.3.0`, and `uv.lock` is unchanged | `88788119714c` | `a2b3bdbe2af1` |
