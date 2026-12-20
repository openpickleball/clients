# SPDX-License-Identifier: Apache-2.0
"""Decides which backend release becomes a client release, and which run publishes it.

"check" picks the release and stops when there is nothing to do. "gate" runs
once the packages are built and tested, and makes sure that only one run asks
for approval. Neither publishes anything. Standard library only, and "gh".
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

BACKEND = "openpickleball/backend"
PYPI = "https://pypi.org/pypi/openpickleball-client/{version}/json"
NPM = "https://registry.npmjs.org/@openpickleball%2Fclient/{version}"
WORKFLOW = "release.yml"
ARTIFACT = "client-packages-"
PUBLISH_JOB = "publish"
# Every status of a run that has not ended.
ACTIVE = ("waiting", "in_progress", "queued", "pending", "requested")
PAGE = 100


class ReleaseError(RuntimeError):
    """A maintainer has to look."""


class Version(NamedTuple):
    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, text: str) -> "Version | None":
        number = r"(0|[1-9][0-9]*)"
        match = re.fullmatch(rf"{number}\.{number}\.{number}", text)
        return cls(*(int(part) for part in match.groups())) if match else None

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True)
class Run:
    """Another run of the release workflow that has not ended."""

    identifier: int
    status: str
    # Known once the run has its packages. None for a dry run.
    version: Version | None
    publishing: bool

    @property
    def waits(self) -> bool:
        return self.status == "waiting"


@dataclass(frozen=True)
class Decision:
    proceed: bool
    reason: str
    cancel: tuple[int, ...] = ()


def newest_release(releases: Iterable[dict[str, Any]]) -> Version | None:
    """The highest published X.Y.Z, whatever order the releases came out in."""
    versions = [
        Version.parse(str(release["tag_name"]).removeprefix("v"))
        for release in releases
        if str(release["tag_name"]).startswith("v")
        and not release["draft"]
        and not release["prerelease"]
    ]
    return max((version for version in versions if version), default=None)


def decide_check(
    version: Version,
    *,
    released: Version | None,
    on_pypi: bool,
    on_npm: bool,
    runs: Iterable[Run],
) -> Decision:
    if released and released >= version:
        return Decision(False, f"The clients are already released as {released}.")
    for run in runs:
        if run.publishing:
            return Decision(False, f"Run {run.identifier} is publishing.")
        if run.waits and run.version == version:
            return Decision(False, f"Run {run.identifier} waits for approval of {version}.")
    if on_pypi or on_npm:
        where = " and ".join(name for name, has in (("PyPI", on_pypi), ("npm", on_npm)) if has)
        raise ReleaseError(
            f"{where} already has {version}, but it is not released here. Rerun the failed jobs "
            "of the run that published it. A new run would build other files."
        )
    return Decision(True, f"Building {version}.")


def decide_gate(version: Version, own_run: int, runs: Iterable[Run]) -> Decision:
    others = [run for run in runs if run.identifier != own_run]
    for run in others:
        if run.publishing:
            return Decision(False, f"Run {run.identifier} is publishing.")
        if run.version and run.version > version:
            return Decision(False, f"Run {run.identifier} has the newer {run.version}.")
        # Of two runs that get here together, the one that started first goes on.
        if run.version == version and (run.waits or run.identifier < own_run):
            return Decision(False, f"Run {run.identifier} already has {version}.")
    older = [run.identifier for run in others if run.waits and run.version]
    return Decision(True, f"{version} is ready for approval.", tuple(older))


def read_run(
    run: dict[str, Any], artifacts: Iterable[dict[str, Any]], jobs: Iterable[dict[str, Any]]
) -> Run:
    versions = [
        Version.parse(artifact["name"].removeprefix(ARTIFACT))
        for artifact in artifacts
        if artifact["name"].startswith(ARTIFACT)
    ]
    publishing = any(
        job["name"] == PUBLISH_JOB
        # A job that waits for approval is "waiting". Once it ended well, the
        # run still has to make the release here.
        and (job["status"] in ("queued", "in_progress") or job["conclusion"] == "success")
        for job in jobs
    )
    version = next((version for version in versions if version), None)
    return Run(run["id"], run["status"], version, publishing)


def summary(version: Version, hashes: str) -> str:
    release = f"https://github.com/{BACKEND}/releases"
    return f"""## Clients {version}

Approving publishes these files to PyPI and npm, then makes the release here.

- Backend release: [v{version}]({release}/tag/v{version}). Its document's attestation was checked.
- Changes to the partner contract: [changelog.md]({release}/download/v{version}/changelog.md)
- Both packages passed the sandbox tests against that release.

```text
{hashes.strip()}
```
"""


def run_gh(*arguments: str) -> str:
    done = subprocess.run(["gh", *arguments], check=True, stdout=subprocess.PIPE, text=True)
    return done.stdout


def github_get(path: str) -> Any:
    """Read one object, or every page of a list."""
    found: list[Any] = []
    page = 1
    while True:
        query = f"{'&' if '?' in path else '?'}per_page={PAGE}&page={page}"
        answer = json.loads(run_gh("api", path + query))
        if isinstance(answer, dict):
            if "total_count" not in answer:
                return answer
            answer = next(value for value in answer.values() if isinstance(value, list))
        found += answer
        if len(answer) < PAGE:
            return found
        page += 1


def github_post(path: str) -> None:
    run_gh("api", "--method", "POST", path)


def registry_has(url: str) -> bool:
    """Only a 200 or a 404 is an answer: a guess here could publish twice."""
    try:
        with urllib.request.urlopen(url, timeout=30):  # noqa: S310 (fixed https addresses)
            return True
    except urllib.error.HTTPError as error:
        # The error holds the open answer.
        error.close()
        if error.code == 404:
            return False
        raise ReleaseError(f"{url} answered {error.code}.") from error
    except OSError as error:
        raise ReleaseError(f"{url} did not answer: {error}") from error


def newest_backend_release() -> Version:
    version = newest_release(github_get(f"repos/{BACKEND}/releases"))
    if version is None:
        raise ReleaseError("The backend has no release.")
    return version


def active_runs(repository: str) -> list[Run]:
    actions = f"repos/{repository}/actions"
    runs: dict[int, Run] = {}
    for status in ACTIVE:
        for run in github_get(f"{actions}/workflows/{WORKFLOW}/runs?status={status}"):
            if run["head_branch"] == "main":
                base = f"{actions}/runs/{run['id']}"
                runs[run["id"]] = read_run(
                    run, github_get(f"{base}/artifacts"), github_get(f"{base}/jobs")
                )
    return list(runs.values())


def write_output(**values: str) -> None:
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.writelines(f"{name}={value}\n" for name, value in values.items())


def check() -> None:
    version = newest_backend_release()
    if os.environ["DRY_RUN"] == "true" or os.environ["GITHUB_REF"] != "refs/heads/main":
        # Named apart, so that no run takes it for a release that waits.
        decision, name = Decision(True, f"Dry run of {version}: nothing is published."), "dry-run"
    else:
        repository = os.environ["GITHUB_REPOSITORY"]
        decision, name = (
            decide_check(
                version,
                released=newest_release(github_get(f"repos/{repository}/releases")),
                on_pypi=registry_has(PYPI.format(version=version)),
                on_npm=registry_has(NPM.format(version=version)),
                runs=active_runs(repository),
            ),
            str(version),
        )
    print(decision.reason)
    write_output(
        proceed=str(decision.proceed).lower(),
        tag=f"v{version}",
        version=str(version),
        artifact=ARTIFACT + name,
    )


def gate() -> None:
    version = Version.parse(os.environ["VERSION"])
    if version is None:
        raise ReleaseError("VERSION is not a version.")
    repository = os.environ["GITHUB_REPOSITORY"]
    decision = decide_gate(version, int(os.environ["GITHUB_RUN_ID"]), active_runs(repository))
    for identifier in decision.cancel if decision.proceed else ():
        path = f"repos/{repository}/actions/runs/{identifier}"
        # Someone may have approved it since: never cancel a run that publishes.
        if github_get(path)["status"] != "waiting":
            decision = Decision(False, f"Run {identifier} no longer waits for approval.")
            break
        github_post(f"{path}/cancel")
        print(f"Cancelled run {identifier}, which waited with an older version.")
    print(decision.reason)
    write_output(proceed=str(decision.proceed).lower())
    if decision.proceed:
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as file:
            file.write(summary(version, os.environ["HASHES"]))


def newest() -> None:
    print(f"v{newest_backend_release()}")


def main(arguments: list[str] | None = None) -> int:
    commands = {"check": check, "gate": gate, "newest": newest}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=commands)
    options = parser.parse_args(arguments)
    try:
        commands[options.command]()
    except (ReleaseError, subprocess.CalledProcessError) as error:
        print(f"releases: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
