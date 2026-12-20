# SPDX-License-Identifier: Apache-2.0
"""The workflows' shape: what can publish, and what must stay true of every job."""

import base64
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

GITHUB = Path(__file__).resolve().parent.parent / ".github"
FILES = sorted([*GITHUB.glob("workflows/*.yml"), *GITHUB.glob("actions/*/action.yml")])
WORKFLOWS = [file for file in FILES if file.name != "action.yml"]
VERSION = "0.2.0"


def load(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load((GITHUB / "workflows" / name).read_text("utf-8"))
    return loaded


def triggers(workflow: dict[Any, Any]) -> Any:
    # YAML reads the key "on" as true.
    return workflow[True]


def steps(file: Path) -> list[dict[str, Any]]:
    loaded = yaml.safe_load(file.read_text("utf-8"))
    if "runs" in loaded:
        return list(loaded["runs"]["steps"])
    return [step for job in loaded["jobs"].values() for step in job.get("steps", [])]


RELEASE = load("release.yml")
JOBS: dict[str, Any] = RELEASE["jobs"]


# Every workflow


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.parent.name + "/" + file.name)
def test_every_action_is_pinned_to_a_commit(file: Path) -> None:
    uses = re.findall(r"uses: (\S+)(.*)", file.read_text("utf-8"))
    for name, comment in uses:
        if not name.startswith("./"):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", name), name
            assert re.fullmatch(r" # v\d+\.\d+\.\d+", comment), name


@pytest.mark.parametrize("file", WORKFLOWS, ids=lambda file: file.name)
def test_every_workflow_only_reads_by_default(file: Path) -> None:
    permissions = load(file.name)["permissions"]

    assert permissions
    assert set(permissions.values()) == {"read"}


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.parent.name + "/" + file.name)
def test_no_expression_is_pasted_into_a_script(file: Path) -> None:
    for step in steps(file):
        assert "${{" not in step.get("run", "")


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.parent.name + "/" + file.name)
def test_steps_install_only_what_is_locked(file: Path) -> None:
    for step in steps(file):
        script = step.get("run", "")
        assert script.count("uv sync") == script.count("uv sync --locked")
        assert len(re.findall(r"\buv run\b", script)) == script.count("uv run --locked")
        assert script.count("npm ci") == script.count("npm ci --ignore-scripts")
        assert "npm install" not in script
        if "actions/checkout" in step.get("uses", ""):
            assert step["with"]["persist-credentials"] is False
        if "setup-uv" in step.get("uses", ""):
            assert step["with"]["enable-cache"] is False
        if "setup-node" in step.get("uses", ""):
            assert step["with"]["package-manager-cache"] is False
        assert "actions/cache" not in step.get("uses", "")


def test_no_workflow_uses_a_secret() -> None:
    for file in FILES:
        assert "secrets" not in file.read_text("utf-8")


# The release


def test_a_release_starts_daily_or_by_hand_only() -> None:
    assert set(triggers(RELEASE)) == {"schedule", "workflow_dispatch"}
    assert set(triggers(load("packages.yml"))) == {"workflow_call"}


def test_only_these_jobs_can_write() -> None:
    writes = {
        (file.name, name, scope)
        for file in WORKFLOWS
        for name, job in load(file.name)["jobs"].items()
        for scope, access in job.get("permissions", {}).items()
        if access == "write"
    }

    assert writes == {
        ("release.yml", "gate", "actions"),
        ("release.yml", "publish", "id-token"),
        ("release.yml", "release", "contents"),
    }


def test_publishing_needs_the_environment() -> None:
    assert JOBS["publish"]["environment"] == "release"
    assert set(JOBS["publish"]["needs"]) == {"check", "packages", "gate"}
    assert "publish" in JOBS["release"]["needs"]


def test_publishing_runs_none_of_our_code() -> None:
    for name in ("publish", "release"):
        for step in JOBS[name]["steps"]:
            used = step.get("uses", "")
            assert "checkout" not in used
            assert not used.startswith("./")
            assert "python" not in step.get("run", "")


def test_only_publish_names_a_registry_upload() -> None:
    for file in WORKFLOWS:
        for name, job in load(file.name)["jobs"].items():
            text = json.dumps(job)
            uploads = "gh-action-pypi-publish" in text or "npm publish" in text
            assert uploads == ((file.name, name) == ("release.yml", "publish"))
            assert ("gh release create" in text) == (
                (file.name, name) == ("release.yml", "release")
            )


@pytest.mark.parametrize("name", ["gate", "publish", "release"])
def test_a_dry_run_or_another_branch_stops_before_the_gate(name: str) -> None:
    condition = JOBS[name]["if"]

    assert condition.startswith("github.ref == 'refs/heads/main' && !inputs.dry_run")
    assert "||" not in condition


def test_publish_waits_for_the_gates_word() -> None:
    assert JOBS["publish"]["if"].endswith("&& needs.gate.outputs.proceed == 'true'")
    assert JOBS["packages"]["if"] == "needs.check.outputs.proceed == 'true'"


def test_no_release_job_runs_after_a_skipped_or_failed_one() -> None:
    # Each of these replaces GitHub's own rule that every needed job passed.
    for job in JOBS.values():
        for holder in (job, *job.get("steps", [])):
            assert not re.search(r"always|cancelled|failure|success\(", str(holder.get("if", "")))
            assert "continue-on-error" not in holder


def test_the_release_uses_only_these_actions() -> None:
    allowed = ("actions/", "astral-sh/setup-uv@", "pypa/gh-action-pypi-publish@", "./.github/")
    for name in ("release.yml", "packages.yml"):
        text = (GITHUB / "workflows" / name).read_text("utf-8")
        assert all(used.startswith(allowed) for used in re.findall(r"uses: (\S+)", text))


def test_the_files_outlive_a_rerun() -> None:
    [upload] = [
        step
        for step in steps(GITHUB / "workflows" / "packages.yml")
        if "upload-artifact" in step.get("uses", "")
    ]

    assert upload["with"]["retention-days"] >= 30


def test_the_document_must_be_signed_by_the_backends_release() -> None:
    [step] = steps(GITHUB / "actions" / "document" / "action.yml")
    script = " ".join(step["run"].replace("\\\n", " ").split())

    assert step["env"]["BACKEND"] == "openpickleball/backend"
    assert (
        'gh attestation verify openapi.json --bundle openapi.sigstore.json --repo "$BACKEND" '
        '--signer-workflow "$BACKEND/.github/workflows/release.yml" '
        '--source-ref "refs/tags/$TAG" --source-digest "$commit"'
    ) in script
    assert "set -euo pipefail" in script


# What the publish job does before it uploads


class Registries:
    """A folder of built files, and a "curl" that answers for both registries."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.files = {"npm/a.tgz": b"tarball", "pypi/a.whl": b"wheel", "pypi/a.tar.gz": b"sdist"}
        self.hashes = [f"{self.sha256(name)}  {name}" for name in self.files]
        self.pypi: tuple[int, object] = (404, {})
        self.npm: tuple[int, object] = (404, {})

    def sha256(self, name: str) -> str:
        return hashlib.sha256(self.files[name]).hexdigest()

    def npm_integrity(self) -> str:
        digest = hashlib.sha512(self.files["npm/a.tgz"]).digest()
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
        curl = self.folder / "bin" / "curl"
        curl.parent.mkdir()
        curl.write_text(
            '#!/bin/bash\nname=npm; [[ "$*" == *pypi.org* ]] && name=pypi\n'
            'while [ $# -gt 0 ]; do [ "$1" = --output ] && output="$2"; shift; done\n'
            f'cp "{self.folder}/$name.body" "$output"; cat "{self.folder}/$name.status"\n'
        )
        curl.chmod(0o755)
        [step] = [step for step in JOBS["publish"]["steps"] if step.get("id") == "registries"]
        output = self.folder / "output"
        output.touch()
        done = subprocess.run(
            ["bash", "-e", "-c", step["run"]],
            cwd=self.folder,
            env={
                "PATH": f"{curl.parent}:{os.environ['PATH']}",
                "VERSION": VERSION,
                "HASHES": "\n".join(self.hashes),
                "GITHUB_OUTPUT": str(output),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode, output.read_text(), done.stderr


@pytest.fixture
def registries(tmp_path: Path) -> Registries:
    return Registries(tmp_path)


def published(**files: str) -> dict[str, Any]:
    named = [
        {"filename": name.replace("_", "."), "digests": {"sha256": digest}}
        for name, digest in files.items()
    ]
    return {"releases": {"0.1.0": [], VERSION: named}}


def test_a_new_version_may_be_uploaded(registries: Registries) -> None:
    assert registries.check() == (0, "", "")


def test_older_and_odd_versions_do_not_stop_it(registries: Registries) -> None:
    registries.pypi = (200, {"releases": {"0.1.9": [], "0.9.0rc1": [], "9.0.0.dev1": []}})
    registries.npm = (200, {"versions": {"0.0.0": {}, "9.0.0-empty": {}}})

    assert registries.check() == (0, "", "")


@pytest.mark.parametrize("name", ["pypi", "npm"])
def test_a_newer_version_stops_it(registries: Registries, name: str) -> None:
    key = {"pypi": "releases", "npm": "versions"}[name]
    setattr(registries, name, (200, {key: {"0.10.0": {} if name == "npm" else []}}))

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
    registries.pypi = (200, published(a_whl=registries.sha256("pypi/a.whl")))
    registries.npm = (
        200,
        {"versions": {VERSION: {"dist": {"integrity": registries.npm_integrity()}}}},
    )

    assert registries.check() == (0, "npm=done\n", "")


def test_other_files_on_pypi_stop_it(registries: Registries) -> None:
    registries.pypi = (200, published(a_whl="0" * 64))

    code, _, errors = registries.check()

    assert (code, "PyPI has another a.whl" in errors) == (1, True)


def test_another_package_on_npm_stops_it(registries: Registries) -> None:
    registries.npm = (200, {"versions": {VERSION: {"dist": {"integrity": "sha512-other"}}}})

    code, output, errors = registries.check()

    assert (code, output, "npm has another" in errors) == (1, "", True)


def test_a_changed_file_stops_it(registries: Registries) -> None:
    registries.files["pypi/a.whl"] = b"changed"

    assert registries.check()[0] == 1


def test_a_file_the_build_did_not_hash_stops_it(registries: Registries) -> None:
    registries.hashes.pop()

    code, _, errors = registries.check()

    assert (code, "did not hash" in errors) == (1, True)


def test_the_answers_of_many_releases_fit(registries: Registries) -> None:
    # A command's argument has a size limit, which a long history would pass.
    filler = "x" * 300_000
    registries.pypi = (200, {"info": filler, "releases": {}})
    registries.npm = (200, {"readme": filler, "versions": {}})

    assert registries.check() == (0, "", "")
