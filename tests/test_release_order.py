# SPDX-License-Identifier: Apache-2.0
"""What "check" and "gate" read while another run goes on, on GitHub and both registries."""

import io
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tools import releases

ACTIONS = "repos/openpickleball/clients/actions"
VERSION = "0.2.0"


def release(version: str) -> dict[str, Any]:
    return {"tag_name": f"v{version}", "draft": False, "prerelease": False}


class World:
    """GitHub and both registries, which change after something was read."""

    def __init__(self) -> None:
        self.read: list[str] = []
        self.runs: list[dict[str, Any]] = []
        self.artifacts: dict[int, str] = {}
        self.jobs: dict[int, list[dict[str, Any]]] = {}
        self.released: list[dict[str, Any]] = []
        self.registries: dict[str, tuple[int, Any]] = {"pypi": (404, {}), "npm": (404, {})}
        self.after: dict[str, Callable[[], None]] = {}
        self.cancelled: list[str] = []

    def add_run(self, number: int, status: str, version: str, publish: str) -> None:
        """Add a run whose "publish" job has this status."""
        self.runs.append({"id": number, "status": status, "head_branch": "main"})
        self.artifacts[number] = f"client-packages-{version}"
        self.jobs[number] = [{"name": "publish", "status": publish, "conclusion": None}]

    def publish(self, version: str) -> None:
        self.registries = {
            "pypi": (200, {"versions": [version], "files": []}),
            "npm": (200, {"versions": {version: {}}}),
        }

    def was_read(self, name: str) -> None:
        self.read.append(name)
        self.after.pop(name, lambda: None)()

    def run_gh(self, *arguments: str) -> str:
        path = arguments[-1]
        if "POST" in arguments:
            self.cancelled.append(path)
            return ""
        if path.startswith("repos/openpickleball/backend/releases"):
            return json.dumps([release(VERSION)])
        if path.startswith("repos/openpickleball/clients/releases"):
            answer = json.dumps(self.released)
            self.was_read("releases")
            return answer
        if "/workflows/" in path:
            wanted = re.search(r"[?&]status=(\w+)", path)
            runs = [run for run in self.runs if not wanted or run["status"] == wanted[1]]
            answer = json.dumps({"total_count": len(runs), "workflow_runs": runs})
            self.was_read("runs")
            return answer
        found = re.search(r"/runs/(\d+)(?:/(\w+))?", path)
        assert found, path
        number, part = int(found[1]), found[2]
        if part == "artifacts":
            names = [self.artifacts[number]] if number in self.artifacts else []
            return json.dumps({"total_count": 0, part: [{"name": name} for name in names]})
        if part == "jobs":
            return json.dumps({"total_count": 0, part: self.jobs.get(number, [])})
        [run] = [run for run in self.runs if run["id"] == number]
        return json.dumps(run)

    def urlopen(self, request: "str | urllib.request.Request", timeout: float) -> io.BytesIO:
        url = request if isinstance(request, str) else request.full_url
        assert url.startswith("https://")
        name = "pypi" if "pypi.org" in url else "npm"
        status, body = self.registries[name]
        self.was_read(name)
        if status != 200:
            raise urllib.error.HTTPError(url, status, "", {}, None)  # type: ignore[arg-type]
        return io.BytesIO(json.dumps(body).encode())


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> World:
    world = World()
    monkeypatch.setattr(releases, "run_gh", world.run_gh)
    monkeypatch.setattr(urllib.request, "urlopen", world.urlopen)
    for name, value in {
        "GITHUB_REPOSITORY": "openpickleball/clients",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_RUN_ID": "10",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "DRY_RUN": "false",
        "VERSION": VERSION,
        "HASHES": "abc  npm/x.tgz",
        "OPERATIONS": "24 operations",
    }.items():
        monkeypatch.setenv(name, value)
    return world


def proceeds(tmp_path: Path, command: str) -> bool:
    assert releases.main([command]) == 0
    return "proceed=true" in (tmp_path / "output").read_text().splitlines()


def test_check_sees_a_run_that_starts_to_wait_meanwhile(world: World, tmp_path: Path) -> None:
    world.add_run(3, "in_progress", VERSION, publish="waiting")

    def waits() -> None:
        world.runs[0]["status"] = "waiting"

    world.after["runs"] = waits

    assert not proceeds(tmp_path, "check")


@pytest.mark.parametrize("command", ["check", "gate"])
def test_lists_the_runs_once_and_leaves_the_ended_ones(
    world: World, tmp_path: Path, command: str
) -> None:
    # An ended run's artifact stays for weeks, and says nothing about today.
    world.add_run(3, "completed", VERSION, publish="waiting")

    assert proceeds(tmp_path, command)
    assert world.read.count("runs") == 1


def test_check_reads_the_runs_then_the_registries_then_the_releases(world: World) -> None:
    assert releases.main(["check"]) == 0

    assert world.read[0] == "runs"
    assert set(world.read[1:-1]) == {"pypi", "npm"}
    assert world.read[-1] == "releases"


def test_a_release_made_meanwhile_is_no_failure(world: World, tmp_path: Path) -> None:
    """Another run ends between the first look and the last one."""
    world.publish(VERSION)

    def made() -> None:
        world.released = [release(VERSION)]

    world.after["npm"] = made

    assert not proceeds(tmp_path, "check")


@pytest.mark.parametrize("version", [VERSION, "0.10.0"])
def test_gate_stops_for_a_release_made_since_check(
    world: World, tmp_path: Path, version: str
) -> None:
    world.add_run(3, "waiting", "0.1.9", publish="waiting")
    world.released = [release(version)]

    assert not proceeds(tmp_path, "gate")
    assert world.cancelled == []
    assert not (tmp_path / "summary").exists()


def test_gate_goes_on_after_an_older_release(world: World, tmp_path: Path) -> None:
    world.released = [release("0.1.9")]

    assert proceeds(tmp_path, "gate")


def test_gate_reads_the_releases_after_the_runs(world: World, tmp_path: Path) -> None:
    """A run that ends meanwhile is then in one of the two."""
    assert proceeds(tmp_path, "gate")

    assert world.read == ["runs", "releases"]


@pytest.mark.parametrize("status", ["queued", "pending", "requested", "in_progress"])
@pytest.mark.parametrize("command", ["check", "gate"])
def test_an_approved_run_is_publishing_even_while_its_job_is_held(
    world: World, tmp_path: Path, command: str, status: str
) -> None:
    world.add_run(99, "in_progress", "0.1.9", publish=status)

    assert not proceeds(tmp_path, command)


@pytest.mark.parametrize("name", ["pypi", "npm"])
@pytest.mark.parametrize("body", [{}, [], {"message": "try later"}, {"versions": None}])
def test_check_fails_for_a_registry_answer_it_cannot_read(
    world: World, capsys: pytest.CaptureFixture[str], name: str, body: Any
) -> None:
    world.registries[name] = (200, body)

    assert releases.main(["check"]) == 1
    assert "versions" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["pypi", "npm"])
def test_check_fails_for_a_half_published_version(world: World, name: str) -> None:
    world.publish(VERSION)
    world.registries[name] = (404, {})

    assert releases.main(["check"]) == 1


def test_gate_shows_the_approver_the_operations(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPERATIONS", "25 operations; new: made_up_operation")

    assert proceeds(tmp_path, "gate")
    assert "25 operations; new: made_up_operation" in (tmp_path / "summary").read_text()
