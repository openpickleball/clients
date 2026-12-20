# SPDX-License-Identifier: Apache-2.0
"""The workflows' shape: what can publish, and what must stay true of every job."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

GITHUB = Path(__file__).resolve().parent.parent / ".github"
FILES = sorted([*GITHUB.glob("workflows/*.yml"), *GITHUB.glob("actions/*/action.yml")])
WORKFLOWS = [file for file in FILES if file.name != "action.yml"]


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


# Not every folder: pytest writes a README of its own in its cache.
DOCS = sorted([*GITHUB.parent.glob("*.md"), *GITHUB.parent.glob("[a-z]*/README.md")])
TOOLS = sorted(GITHUB.parent.glob("tools/*.py"))


@pytest.mark.parametrize(
    "file", [*FILES, *DOCS, *TOOLS], ids=lambda file: file.parent.name + "/" + file.name
)
def test_a_tags_commit_is_asked_for_by_its_full_name(file: Path) -> None:
    """GitHub answers 422 for "commits/tags/..." when the tag is an annotated one."""
    assert "commits/tags/" not in file.read_text("utf-8")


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
