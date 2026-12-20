# SPDX-License-Identifier: Apache-2.0
"""No job builds a package with tools that uv.lock does not name.

uv builds a package with no wheel in an environment of its own, and fetches
the newest build tools into it, whatever the lock file says. Such a tool could
change what a release holds.
"""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
LOCKED = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))["package"]
WORKFLOWS = {
    file.name: yaml.safe_load(file.read_text("utf-8"))
    for file in sorted((ROOT / ".github/workflows").glob("*.yml"))
}
# The only job that builds one: actionlint comes with no wheel.
BUILDS = ("ci.yml", "lint")


def jobs_with_uv() -> list[Any]:
    return [
        pytest.param(workflow, job, id=f"{name}/{title}", marks=())
        for name, workflow in WORKFLOWS.items()
        for title, job in workflow["jobs"].items()
        if (name, title) != BUILDS
        and any(re.search(r"\buv\b", step.get("run", "")) for step in job.get("steps", []))
    ]


@pytest.mark.parametrize(("workflow", "job"), jobs_with_uv())
def test_uv_may_build_nothing(workflow: dict[str, Any], job: dict[str, Any]) -> None:
    assert (workflow.get("env", {}) | job.get("env", {})).get("UV_NO_BUILD") == "1"
    for step in job["steps"]:
        assert "UV_NO_BUILD" not in step.get("env", {})


def test_only_the_lint_job_builds_and_with_locked_tools() -> None:
    without_wheel = {
        package["name"]
        for package in LOCKED
        if "wheels" not in package and "virtual" not in package["source"]
    }

    assert without_wheel == {"actionlint-py"}
    assert PROJECT["tool"]["uv"]["no-build-isolation-package"] == ["actionlint-py"]
    groups = PROJECT["dependency-groups"]
    # Its own build tools, which uv then takes from the lock file.
    wanted = {re.split(r"[=<>]", name)[0] for name in groups["workflows"]}
    assert {"actionlint-py", "requests", "semver", "setuptools", "wheel"} <= wanted
    assert not any("actionlint" in name for name in groups["dev"])


def test_everything_else_comes_from_the_package_index() -> None:
    sources = {next(iter(package["source"])) for package in LOCKED}

    assert sources == {"registry", "virtual"}


def test_uv_is_pinned_in_one_place() -> None:
    assert re.fullmatch(r"==\d+\.\d+\.\d+", PROJECT["tool"]["uv"]["required-version"])
    for workflow in WORKFLOWS.values():
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                if "setup-uv" in step.get("uses", ""):
                    # With neither, the action reads the pin from pyproject.toml.
                    assert "version" not in step["with"]
                    file = step["with"].get("version-file", "pyproject.toml")
                    assert Path(file).name == "pyproject.toml"


def test_a_job_with_the_repository_elsewhere_says_where_the_pin_is() -> None:
    steps = WORKFLOWS["ci.yml"]["jobs"]["generated-diff"]["steps"]
    files = [step["with"].get("version-file") for step in steps if "setup-uv" in str(step)]

    assert files == ["base/pyproject.toml", "head/pyproject.toml"]
