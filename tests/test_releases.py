# SPDX-License-Identifier: Apache-2.0
"""Which backend release becomes a client release, and which run may publish it."""

import io
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from tools import releases
from tools.releases import (
    ReleaseError,
    Run,
    Version,
    decide_check,
    decide_gate,
    newest_release,
    read_run,
    registry_has,
    summary,
)

V1, V2, V3 = Version(0, 1, 9), Version(0, 2, 0), Version(0, 10, 0)


def release(tag: str, **changes: Any) -> dict[str, Any]:
    return {"tag_name": tag, "draft": False, "prerelease": False} | changes


def other(identifier: int, status: str, version: Version | None, *, publishing: bool) -> Run:
    return Run(identifier, status, version, publishing, waits=status == "waiting")


def test_takes_the_highest_version_not_the_latest_one() -> None:
    listed = [release("v0.2.0"), release("v0.10.0"), release("v0.9.9")]

    assert newest_release(listed) == V3


@pytest.mark.parametrize(
    "ignored",
    [
        release("v9.0.0", draft=True),
        release("v9.0.0", prerelease=True),
        release("v9.0.0-rc1"),
        release("9.0.0"),
        release("v9.0"),
        release("v09.0.0"),
        release("nightly"),
    ],
)
def test_ignores_anything_but_a_published_version(ignored: dict[str, Any]) -> None:
    assert newest_release([ignored, release("v0.2.0")]) == V2
    assert newest_release([ignored]) is None


def check(**changes: Any) -> releases.Decision:
    known: dict[str, Any] = {"released": None, "on_pypi": False, "on_npm": False, "runs": []}
    return decide_check(V2, **known | changes)


def test_a_new_backend_release_goes_on() -> None:
    assert check().proceed
    assert check(released=V1).proceed


@pytest.mark.parametrize("released", [V2, V3])
def test_stops_when_this_version_or_a_newer_one_is_out(released: Version) -> None:
    assert not check(released=released, on_pypi=True, on_npm=True).proceed


def test_stops_when_a_run_waits_for_the_same_version() -> None:
    assert not check(runs=[other(1, "waiting", V2, publishing=False)]).proceed
    assert check(runs=[other(1, "waiting", V1, publishing=False)]).proceed
    assert check(runs=[other(1, "in_progress", V2, publishing=False)]).proceed


def test_stops_while_a_run_publishes() -> None:
    publishing = other(1, "in_progress", V2, publishing=True)

    assert not check(on_pypi=True, runs=[publishing]).proceed


@pytest.mark.parametrize("has", [{"on_pypi": True}, {"on_npm": True}])
def test_a_half_published_version_is_a_failure(has: dict[str, bool]) -> None:
    with pytest.raises(ReleaseError, match="failed jobs"):
        check(**has)


def test_the_gate_opens_when_no_other_run_is_in_the_way() -> None:
    decision = decide_gate(V2, 10, released=None, runs=[])

    assert (decision.proceed, decision.cancel) == (True, ())


@pytest.mark.parametrize(
    "run",
    [
        other(1, "waiting", V2, publishing=False),
        other(99, "waiting", V2, publishing=False),
        other(1, "in_progress", V2, publishing=False),
        other(1, "in_progress", V1, publishing=True),
        other(99, "in_progress", None, publishing=True),
        other(99, "waiting", V3, publishing=False),
        other(99, "in_progress", V3, publishing=False),
    ],
)
def test_the_gate_stays_closed_for_another_run(run: Run) -> None:
    decision = decide_gate(
        V2, 10, released=V1, runs=[run, other(5, "waiting", V1, publishing=False)]
    )

    assert (decision.proceed, decision.cancel) == (False, ())


@pytest.mark.parametrize(
    "run",
    [
        # It sees this run's packages and lower ID, and stops itself.
        other(99, "in_progress", V2, publishing=False),
        # Still building, or a dry run.
        other(1, "in_progress", None, publishing=False),
        other(1, "in_progress", V1, publishing=False),
        # This run itself.
        other(10, "in_progress", V2, publishing=False),
    ],
)
def test_the_gate_opens_beside_a_run_that_is_not_in_the_way(run: Run) -> None:
    decision = decide_gate(V2, 10, released=None, runs=[run])

    assert (decision.proceed, decision.cancel) == (True, ())


def test_a_newer_version_cancels_the_older_ones_that_wait() -> None:
    runs = [other(1, "waiting", V1, publishing=False), other(2, "waiting", None, publishing=False)]

    assert decide_gate(V2, 10, released=V1, runs=runs).cancel == (1,)


@pytest.mark.parametrize(
    ("artifacts", "jobs", "expected"),
    [
        (["client-packages-0.2.0"], [("publish", "waiting", None)], (V2, False)),
        (["client-packages-0.2.0"], [("publish", "in_progress", None)], (V2, True)),
        (["client-packages-0.2.0"], [("publish", "queued", None)], (V2, True)),
        (["client-packages-0.2.0"], [("publish", "pending", None)], (V2, True)),
        (["client-packages-0.2.0"], [("publish", "completed", "success")], (V2, True)),
        (["client-packages-0.2.0"], [("publish", "completed", "failure")], (V2, False)),
        (["client-packages-0.2.0"], [("publish", "completed", "skipped")], (V2, False)),
        (
            ["client-packages-dry-run"],
            [("build", "completed", "success")],
            (None, False),
        ),
        ([], [("check", "in_progress", None)], (None, False)),
    ],
)
def test_reads_what_a_run_holds(
    artifacts: list[str],
    jobs: list[tuple[str, str, str | None]],
    expected: tuple[Version | None, bool],
) -> None:
    run = read_run(
        {"id": 7, "status": "in_progress"},
        [{"name": name} for name in artifacts],
        [{"name": name, "status": status, "conclusion": end} for name, status, end in jobs],
    )

    assert (run.identifier, run.status) == (7, "in_progress")
    assert (run.version, run.publishing) == expected
    assert run.waits is ("waiting" in [status for _, status, _ in jobs])


def answering(monkeypatch: pytest.MonkeyPatch, status: int, body: bytes = b"") -> None:
    def urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        url = request.full_url
        assert url.startswith("https://")
        assert "application/vnd.pypi.simple.v1+json" in str(request.get_header("Accept"))
        if status != 200:
            raise urllib.error.HTTPError(url, status, "", {}, None)  # type: ignore[arg-type]
        return io.BytesIO(body)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


@pytest.mark.parametrize(
    ("body", "has"),
    [
        (b'{"versions": ["0.1.9", "0.2.0"]}', True),
        (b'{"versions": ["0.1.9", "0.2.01"]}', False),
        (b'{"versions": {"0.2.0": {}}}', True),
        (b'{"versions": {}}', False),
    ],
)
def test_asks_a_registry(monkeypatch: pytest.MonkeyPatch, body: bytes, has: bool) -> None:
    answering(monkeypatch, 200, body)

    assert registry_has("https://registry.example/x", V2) is has


def test_only_a_404_means_nothing_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    answering(monkeypatch, 404)

    assert registry_has("https://registry.example/x", V2) is False


def test_a_web_page_is_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    answering(monkeypatch, 200, b"<html>")

    with pytest.raises(ReleaseError, match="not JSON"):
        registry_has("https://registry.example/x", V2)


@pytest.mark.parametrize("status", [301, 403, 429, 500, 503])
def test_any_other_registry_answer_is_a_failure(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    answering(monkeypatch, status)

    with pytest.raises(ReleaseError, match=str(status)):
        registry_has("https://registry.example/x", V2)


class FakeGitHub:
    """Answers "gh api" from a table, and records what was cancelled."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {
            "repos/openpickleball/backend/releases": [release("v0.2.0")],
            "repos/openpickleball/clients/releases": [],
        }
        self.cancelled: list[str] = []

    def get(self, path: str) -> Any:
        return self.answers.get(path, [])

    def post(self, path: str) -> None:
        self.cancelled.append(path)

    def add_run(self, identifier: int, status: str, version: str, branch: str = "main") -> None:
        base = "repos/openpickleball/clients/actions"
        run = {"id": identifier, "status": status, "head_branch": branch}
        self.answers.setdefault(f"{base}/workflows/release.yml/runs", []).append(run)
        self.answers[f"{base}/runs/{identifier}"] = run
        self.answers[f"{base}/runs/{identifier}/artifacts"] = [
            {"name": f"client-packages-{version}"}
        ]


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(releases, "github_get", fake.get)
    monkeypatch.setattr(releases, "github_post", fake.post)
    monkeypatch.setattr(releases, "registry_has", lambda url, version: False)
    for name, value in {
        "GITHUB_REPOSITORY": "openpickleball/clients",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_RUN_ID": "10",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "DRY_RUN": "false",
        "OPERATIONS": "24 operations",
    }.items():
        monkeypatch.setenv(name, value)
    return fake


def outputs(tmp_path: Path) -> dict[str, str]:
    lines = (tmp_path / "output").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines)


def test_check_names_the_release_to_build(github: FakeGitHub, tmp_path: Path) -> None:
    assert releases.main(["check"]) == 0

    assert outputs(tmp_path) == {
        "proceed": "true",
        "tag": "v0.2.0",
        "version": "0.2.0",
        "artifact": "client-packages-0.2.0",
    }


@pytest.mark.parametrize(
    ("name", "value"), [("DRY_RUN", "true"), ("GITHUB_REF", "refs/heads/another")]
)
def test_a_dry_run_is_never_taken_for_a_release(
    github: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    # A dry run builds even what is already released.
    github.answers["repos/openpickleball/clients/releases"] = [release("v0.2.0")]

    assert releases.main(["check"]) == 0

    assert outputs(tmp_path)["proceed"] == "true"
    assert outputs(tmp_path)["artifact"] == "client-packages-dry-run"


def test_check_stops_for_a_run_that_waits(github: FakeGitHub, tmp_path: Path) -> None:
    github.add_run(3, "waiting", "0.2.0")

    assert releases.main(["check"]) == 0
    assert outputs(tmp_path)["proceed"] == "false"


@pytest.mark.parametrize("stage", ["waiting", "queued"])
def test_check_leaves_its_own_run_out(github: FakeGitHub, tmp_path: Path, stage: str) -> None:
    """GitHub may list the later jobs of this run already."""
    github.add_run(10, "in_progress", "0.2.0")
    jobs = [{"name": "publish", "status": stage, "conclusion": None}]
    github.answers["repos/openpickleball/clients/actions/runs/10/jobs"] = jobs

    assert releases.main(["check"]) == 0
    assert outputs(tmp_path)["proceed"] == "true"


def test_check_ignores_runs_of_other_branches(github: FakeGitHub, tmp_path: Path) -> None:
    github.add_run(3, "waiting", "0.2.0", branch="another")

    assert releases.main(["check"]) == 0
    assert outputs(tmp_path)["proceed"] == "true"


def test_check_fails_for_a_half_published_version(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(releases, "registry_has", lambda url, version: "pypi.org" in url)

    assert releases.main(["check"]) == 1
    assert "failed jobs" in capsys.readouterr().err


@pytest.mark.parametrize("still", [True, False])
def test_gate_cancels_an_older_run_only_while_it_waits(
    github: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, still: bool
) -> None:
    github.add_run(3, "waiting", "0.1.9")
    path = "repos/openpickleball/clients/actions/runs/3"
    if not still:
        github.answers[path] = {"id": 3, "status": "in_progress"}
    monkeypatch.setenv("VERSION", "0.2.0")
    monkeypatch.setenv("HASHES", "abc  npm/x.tgz")

    assert releases.main(["gate"]) == 0

    assert github.cancelled == ([f"{path}/cancel"] if still else [])
    # Approved at the last moment, the older run is publishing: let it finish.
    assert outputs(tmp_path)["proceed"] == ("true" if still else "false")


def test_gate_writes_what_the_approver_reads(
    github: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VERSION", "0.2.0")
    monkeypatch.setenv("HASHES", "abc  npm/x.tgz\ndef  pypi/y.whl")

    assert releases.main(["gate"]) == 0

    text = (tmp_path / "summary").read_text()
    assert text == summary(V2, "abc  npm/x.tgz\ndef  pypi/y.whl", "24 operations")
    for part in (
        "0.2.0",
        "https://github.com/openpickleball/backend/releases/tag/v0.2.0",
        "https://github.com/openpickleball/backend/releases/download/v0.2.0/changelog.md",
        "abc  npm/x.tgz",
        "sandbox",
        "24 operations",
    ):
        assert part in text


def test_gate_refuses_a_version_that_is_none(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VERSION", "0.2.0; echo")

    assert releases.main(["gate"]) == 1


def test_newest_prints_the_tag(github: FakeGitHub, capsys: pytest.CaptureFixture[str]) -> None:
    assert releases.main(["newest"]) == 0
    assert capsys.readouterr().out == "v0.2.0\n"


@pytest.mark.parametrize("wrap", [lambda items: items, lambda i: {"total_count": 9, "jobs": i}])
def test_reads_every_page(monkeypatch: pytest.MonkeyPatch, wrap: Any) -> None:
    asked: list[str] = []

    def run_gh(*arguments: str) -> str:
        asked.append(arguments[-1])
        return json.dumps(wrap([1] * 100 if len(asked) == 1 else [2]))

    monkeypatch.setattr(releases, "run_gh", run_gh)

    assert releases.github_get("repos/x/jobs?a=b") == [*([1] * 100), 2]
    assert asked == [f"repos/x/jobs?a=b&per_page=100&page={page}" for page in (1, 2)]


def test_reads_one_object(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(releases, "run_gh", lambda *arguments: '{"id": 3}')

    assert releases.github_get("repos/x/runs/3") == {"id": 3}
