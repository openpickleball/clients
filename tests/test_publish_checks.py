# SPDX-License-Identifier: Apache-2.0
"""What the last two jobs of a release check before they change anything."""

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

FILE = Path(__file__).resolve().parent.parent / ".github/workflows/release.yml"
JOBS: dict[str, Any] = yaml.safe_load(FILE.read_text("utf-8"))["jobs"]
VERSION = "0.2.0"
COMMIT = "a" * 40
WHEEL = f"openpickleball_client-{VERSION}-py3-none-any.whl"
SDIST = f"openpickleball_client-{VERSION}.tar.gz"
TARBALL = f"openpickleball-client-{VERSION}.tgz"


def script_with(job: str, text: str) -> tuple[int, str]:
    """The place and the script of the one step that holds this text."""
    [found] = [
        (place, step["run"])
        for place, step in enumerate(JOBS[job]["steps"])
        if text in step.get("run", "")
    ]
    return found


def run(
    folder: Path, script: str, commands: dict[str, str], **environment: str
) -> "subprocess.CompletedProcess[str]":
    """Run a step as GitHub does, with these commands in place of the real ones."""
    bin_folder = folder / "bin"
    bin_folder.mkdir(exist_ok=True)
    for name, content in commands.items():
        (bin_folder / name).write_text(f"#!/bin/bash\n{content}\n")
        (bin_folder / name).chmod(0o755)
    return subprocess.run(
        ["bash", "-e", "-c", script],
        cwd=folder,
        env={"PATH": f"{bin_folder}:{os.environ['PATH']}", **environment},
        capture_output=True,
        text=True,
        check=False,
    )


# Two runs, or a rerun


def test_only_one_run_publishes_at_a_time() -> None:
    """A rerun skips "gate", so only this stands between two of them."""
    concurrency = JOBS["publish"]["concurrency"]

    # A group named after the version or the run would hold nobody up.
    assert concurrency == {"group": "publish", "cancel-in-progress": False}


def test_the_registries_are_read_by_the_job_that_publishes() -> None:
    """And so after it holds the group, and before its first upload."""
    place, _ = script_with("publish", "registry.npmjs.org")
    uploads = [
        number
        for number, step in enumerate(JOBS["publish"]["steps"])
        if "gh-action-pypi-publish" in step.get("uses", "") or "npm publish" in step.get("run", "")
    ]

    assert len(uploads) == 2
    assert place < min(uploads)


@pytest.mark.parametrize(
    ("npm", "good"), [("11.5.0", False), ("10.99.0", False), ("11.5.1", True), ("11.10.0", True)]
)
def test_npm_is_new_enough_before_anything_is_uploaded(
    tmp_path: Path, npm: str, good: bool
) -> None:
    place, script = script_with("publish", "npm --version")
    [pypi] = [
        number
        for number, step in enumerate(JOBS["publish"]["steps"])
        if "gh-action-pypi-publish" in step.get("uses", "")
    ]

    assert place < pypi
    assert (run(tmp_path, script, {"npm": f"echo {npm}"}).returncode == 0) is good


# The registries


class Registries:
    """A folder of built files, and a "curl" that answers for both registries."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.files = {
            f"npm/{TARBALL}": b"tarball",
            f"pypi/{WHEEL}": b"wheel",
            f"pypi/{SDIST}": b"sdist",
        }
        self.hashes = [f"{self.sha256(name)}  {name}" for name in self.files]
        self.pypi: tuple[int, object] = (404, {})
        self.npm: tuple[int, object] = (404, {})

    def sha256(self, name: str) -> str:
        return hashlib.sha256(self.files[name]).hexdigest()

    def npm_integrity(self) -> str:
        digest = hashlib.sha512(self.files[f"npm/{TARBALL}"]).digest()
        return "sha512-" + base64.b64encode(digest).decode()

    def check(self) -> tuple[int, str, str]:
        """Run the step's own script. Return its exit code, outputs, and errors."""
        for name, content in self.files.items():
            file = self.folder / "dist" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
        for name, (status, body) in (("pypi", self.pypi), ("npm", self.npm)):
            (self.folder / f"{name}.status").write_text(str(status))
            (self.folder / f"{name}.body").write_text(json.dumps(body))
        curl = (
            'name=npm; [[ "$*" == *pypi.org* ]] && name=pypi\n'
            # PyPI answers with a web page unless it is asked for this.
            'if [ $name = pypi ] && [[ "$*" != *application/vnd.pypi.simple.v1+json* ]]; then\n'
            "  echo 'No Accept header.' >&2; exit 22\nfi\n"
            'while [ $# -gt 0 ]; do [ "$1" = --output ] && output="$2"; shift; done\n'
            f'cp "{self.folder}/$name.body" "$output"; cat "{self.folder}/$name.status"'
        )
        output = self.folder / "output"
        output.touch()
        done = run(
            self.folder,
            script_with("publish", "registry.npmjs.org")[1],
            {"curl": curl},
            VERSION=VERSION,
            HASHES="\n".join(self.hashes),
            GITHUB_OUTPUT=str(output),
        )
        return done.returncode, output.read_text(), done.stderr


@pytest.fixture
def registries(tmp_path: Path) -> Registries:
    return Registries(tmp_path)


def on_pypi(*versions: str, **files: str) -> dict[str, Any]:
    """PyPI's Simple API answer, with the sha256 of this version's files."""
    names = {"wheel": WHEEL, "sdist": SDIST}
    listed = [
        {"filename": names.get(name, name), "hashes": {"sha256": digest}}
        for name, digest in files.items()
    ]
    return {"name": "openpickleball-client", "versions": list(versions), "files": listed}


def test_a_new_version_may_be_uploaded(registries: Registries) -> None:
    assert registries.check() == (0, "", "")


def test_older_and_odd_versions_do_not_stop_it(registries: Registries) -> None:
    registries.pypi = (200, on_pypi("0.1.9", "0.9.0rc1", "9.0.0.dev1"))
    registries.npm = (200, {"versions": {"0.0.0": {}, "9.0.0-empty": {}}})

    assert registries.check() == (0, "", "")


@pytest.mark.parametrize("name", ["pypi", "npm"])
def test_a_newer_version_stops_it(registries: Registries, name: str) -> None:
    body = on_pypi("0.10.0") if name == "pypi" else {"versions": {"0.10.0": {}}}
    setattr(registries, name, (200, body))

    code, _, errors = registries.check()

    assert code == 1
    assert "newer version: 0.10.0" in errors


@pytest.mark.parametrize("name", ["pypi", "npm"])
@pytest.mark.parametrize("status", [0, 403, 429, 500])
def test_an_unclear_registry_answer_stops_it(
    registries: Registries, name: str, status: int
) -> None:
    setattr(registries, name, (status, {}))

    code, output, errors = registries.check()

    assert (code, output) == (1, "")
    assert f"answered {status}" in errors


def test_a_rerun_goes_on_with_the_same_files(registries: Registries) -> None:
    registries.pypi = (200, on_pypi("0.1.0", VERSION, wheel=registries.sha256(f"pypi/{WHEEL}")))
    registries.npm = (
        200,
        {"versions": {VERSION: {"dist": {"integrity": registries.npm_integrity()}}}},
    )

    assert registries.check() == (0, "npm=done\n", "")


def test_other_files_on_pypi_stop_it(registries: Registries) -> None:
    registries.pypi = (200, on_pypi(VERSION, wheel="0" * 64))

    code, _, errors = registries.check()

    assert (code, f"PyPI has another {WHEEL}" in errors) == (1, True)


def test_another_package_on_npm_stops_it(registries: Registries) -> None:
    registries.npm = (200, {"versions": {VERSION: {"dist": {"integrity": "sha512-other"}}}})

    code, output, errors = registries.check()

    assert (code, output, "npm has another" in errors) == (1, "", True)


def test_a_changed_file_stops_it(registries: Registries) -> None:
    registries.files[f"pypi/{WHEEL}"] = b"changed"

    assert registries.check()[0] == 1


def test_a_file_the_build_did_not_hash_stops_it(registries: Registries) -> None:
    registries.hashes.pop()

    code, _, errors = registries.check()

    assert (code, "did not hash" in errors) == (1, True)


def test_the_answers_of_many_releases_fit(registries: Registries) -> None:
    # A command's argument has a size limit, which a long history would pass.
    filler = "x" * 300_000
    registries.pypi = (200, {"meta": filler} | on_pypi())
    registries.npm = (200, {"readme": filler, "versions": {}})

    assert registries.check() == (0, "", "")


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("pypi", {}),
        ("pypi", {"releases": {}}),
        ("pypi", {"versions": []}),
        ("pypi", {"files": []}),
        ("pypi", {"versions": None, "files": []}),
        ("pypi", {"versions": [VERSION], "files": [{"filename": WHEEL}]}),
        ("pypi", {"versions": [VERSION], "files": [{"filename": WHEEL, "hashes": {}}]}),
        ("npm", {}),
        ("npm", {"error": "try later"}),
        ("npm", {"versions": None}),
        ("npm", {"versions": []}),
        ("npm", {"versions": {VERSION: {}}}),
        ("npm", {"versions": {VERSION: {"dist": {"shasum": "a"}}}}),
    ],
)
def test_an_answer_without_what_it_reads_stops_it(
    registries: Registries, name: str, body: object
) -> None:
    setattr(registries, name, (200, body))

    code, output, errors = registries.check()

    assert code != 0
    assert output == ""
    assert "cannot read" in errors


def test_another_versions_files_do_not_stop_it(registries: Registries) -> None:
    older = {"openpickleball_client-0.1.0-py3-none-any.whl": "0" * 64}
    registries.pypi = (200, on_pypi("0.1.0", **older))

    assert registries.check() == (0, "", "")


# The release here


def make_release(folder: Path, refs: str, commit: str = COMMIT) -> tuple[int, str, str]:
    """Run the step that makes the release. Return its code, its "gh" calls, and errors."""
    files = {f"npm/{TARBALL}": b"tarball", f"pypi/{WHEEL}": b"wheel"}
    for name, content in files.items():
        (folder / "dist" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "dist" / name).write_bytes(content)
    calls = folder / "calls"
    gh = f"""echo "$*" >> '{calls}'
case "$*" in
  *matching-refs*) {refs} ;;
  *commits/refs/tags/*) echo '{{"sha": "{commit}"}}' ;;
  *releases/tags/*) exit 1 ;;
esac"""
    done = run(
        folder,
        script_with("release", "gh release create")[1],
        {"gh": gh},
        GH_REPO="openpickleball/clients",
        GITHUB_SHA=COMMIT,
        TAG=f"v{VERSION}",
        VERSION=VERSION,
        HASHES="\n".join(f"{hashlib.sha256(c).hexdigest()}  {n}" for n, c in files.items()),
    )
    return done.returncode, calls.read_text(), done.stderr


def ref(name: str) -> str:
    """The answer for one tag, whose own object may be no commit."""
    body = [{"ref": f"refs/tags/{name}", "object": {"type": "tag", "sha": "c" * 40}}]
    return f"echo '{json.dumps(body)}'"


def test_makes_the_tag_and_the_release(tmp_path: Path) -> None:
    code, calls, errors = make_release(tmp_path, "echo '[]'")

    assert (code, errors) == (0, "")
    assert f"release create v{VERSION} --target {COMMIT}" in calls


@pytest.mark.parametrize("name", [f"v{VERSION}", f"v{VERSION}1"])
def test_goes_on_with_its_own_tag(tmp_path: Path, name: str) -> None:
    code, calls, _ = make_release(tmp_path, ref(name))

    assert code == 0
    assert "release create" in calls


def test_stops_for_a_tag_of_another_commit(tmp_path: Path) -> None:
    code, calls, errors = make_release(tmp_path, ref(f"v{VERSION}"), commit="b" * 40)

    assert code == 1
    assert "release create" not in calls
    assert f"v{VERSION} already points at {'b' * 40}" in errors


def test_stops_when_the_tags_cannot_be_read(tmp_path: Path) -> None:
    code, calls, _ = make_release(tmp_path, "exit 1")

    assert code != 0
    assert "release create" not in calls
