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


def test_uv_is_pinned_in_one_place_that_only_the_workflows_read() -> None:
    """Dependabot runs a uv of its own, and stops at a pin in pyproject.toml."""
    assert "required-version" not in PROJECT["tool"]["uv"]
    assert "required-version" not in (ROOT / "python/pyproject.toml").read_text("utf-8")
    assert not list(ROOT.glob("uv.toml"))

    action = yaml.safe_load((ROOT / ".github/actions/uv/action.yml").read_text("utf-8"))
    [step] = action["runs"]["steps"]
    assert step["uses"].startswith("astral-sh/setup-uv@")
    assert re.fullmatch(r"\d+\.\d+\.\d+", step["with"]["version"])


def test_every_job_gets_the_pinned_uv_before_it_uses_it() -> None:
    for name, workflow in WORKFLOWS.items():
        for title, job in workflow["jobs"].items():
            ready = False
            for step in job.get("steps", []):
                assert "setup-uv" not in step.get("uses", ""), f"{name}/{title}"
                ready = ready or step.get("uses", "").endswith("/.github/actions/uv")
                if re.search(r"\buv (sync|run|lock|pip|tool)\b", step.get("run", "")):
                    assert ready, f"{name}/{title}"


def test_each_side_of_the_comparison_gets_its_own_uv() -> None:
    steps = WORKFLOWS["ci.yml"]["jobs"]["generated-diff"]["steps"]
    order = [
        step.get("working-directory") or step["uses"]
        for step in steps
        if "uv sync" in step.get("run", "") or step.get("uses", "").endswith("/actions/uv")
    ]

    assert order == ["./base/.github/actions/uv", "base", "./head/.github/actions/uv", "head"]


def test_dependabot_updates_the_uv_action() -> None:
    config = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text("utf-8"))
    [actions] = [one for one in config["updates"] if one["package-ecosystem"] == "github-actions"]

    assert "/.github/actions/uv" in actions["directories"]
