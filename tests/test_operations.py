# SPDX-License-Identifier: Apache-2.0
"""A partner operation that gets lost stops the build, and a new one is shown."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tools import build
from tools.build import BuildError, write_prepared

ROOT = Path(__file__).resolve().parent.parent
# The release's own document, which the checks need for the generated code too.
REAL = ROOT / "openapi.json"


def real() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(REAL.read_text("utf-8"))
    return loaded


def partner_operations(document: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        operation
        for item in document["paths"].values()
        for operation in item.values()
        if isinstance(operation, dict)
        and any("PartnerAuth" in one for one in operation.get("security", []))
    ]


def written(tmp_path: Path, document: dict[str, Any]) -> Path:
    file = tmp_path / "document.json"
    file.write_text(json.dumps(document), encoding="utf-8")
    return file


def described(file: Path) -> str:
    command = [sys.executable, "-m", "tools.operations", str(file)]
    done = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
    return done.stdout


def test_the_real_document_has_every_known_operation(tmp_path: Path) -> None:
    write_prepared(REAL, tmp_path / "prepared.json")

    kept = partner_operations(json.loads((tmp_path / "prepared.json").read_text("utf-8")))
    assert {one["operationId"] for one in kept} == {
        one["operationId"] for one in partner_operations(real())
    }
    assert described(REAL).startswith(f"{len(kept)} operations")


def test_a_lost_operation_stops_the_build(tmp_path: Path) -> None:
    document = real()
    lost = partner_operations(document)[0]
    lost["security"] = [{"SessionAuth": []}]

    with pytest.raises(BuildError, match=lost["operationId"]):
        write_prepared(written(tmp_path, document), tmp_path / "prepared.json")


def test_a_new_operation_needs_no_edit_and_is_named(tmp_path: Path) -> None:
    document = real()
    first = partner_operations(document)[0]
    document["paths"]["/made-up"] = {"get": first | {"operationId": "made_up_operation"}}
    file = written(tmp_path, document)

    write_prepared(file, tmp_path / "prepared.json")

    # The release can have new operations of its own, named on the same line.
    _, new = described(file).split("new: ")
    assert "made_up_operation" in new.strip().split(", ")


def lose_one(tmp_path: Path) -> tuple[Path, str]:
    document = real()
    lost = partner_operations(document)[0]
    lost["security"] = [{"SessionAuth": []}]
    return written(tmp_path, document), lost["operationId"]


def test_a_comparison_goes_on_without_a_lost_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The base of a pull request that drops one still has the old list."""
    document, lost = lose_one(tmp_path)
    python, typescript = tmp_path / "python", tmp_path / "typescript"
    seen: list[str] = []

    def generate_python(prepared: Path, project: Path) -> None:
        seen.append(prepared.read_text("utf-8"))
        for name in build.GENERATED_PYTHON:
            (project / build.PYTHON_PACKAGE / name).mkdir(parents=True)

    def generate_typescript(prepared: Path, project: Path) -> None:
        (project / "src").mkdir(parents=True)
        (project / build.GENERATED_TYPESCRIPT).touch()

    monkeypatch.setattr(build, "stage", lambda scratch: (python, typescript))
    monkeypatch.setattr(build, "generate_python", generate_python)
    monkeypatch.setattr(build, "generate_typescript", generate_typescript)

    output = tmp_path / "output"
    assert build.main([str(document), "--generated-only", "--output", str(output)]) == 0
    assert f'"{lost}"' not in seen[0]


@pytest.mark.parametrize("mode", [["--in-place"], ["--version", "0.2.0"]])
def test_every_other_build_stops_for_a_lost_operation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: list[str]
) -> None:
    document, lost = lose_one(tmp_path)

    assert build.main([str(document), *mode, "--output", str(tmp_path / "output")]) == 1
    assert lost in capsys.readouterr().err
