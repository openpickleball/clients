# SPDX-License-Identifier: Apache-2.0
"""The parts of the build that decide the version and the operations."""

from pathlib import Path

import pytest

from tools.build import BuildError, check_operations, check_version, replace_once


@pytest.mark.parametrize("version", ["0.2.0", "1.0.0", "10.20.30", "2026.12.0"])
def test_accepts_a_release_version(version: str) -> None:
    assert check_version(version) == version


@pytest.mark.parametrize(
    "version",
    [
        "v0.2.0",
        "0.2",
        "0.2.0.1",
        "01.2.0",
        "2027.01.0",
        "0.2.0-rc1",
        "0.2.0+x",
        "",
        "0.2.0\n",
        "\u0660.2.0",
    ],
)
def test_refuses_any_other_version(version: str) -> None:
    with pytest.raises(BuildError, match=r"X\.Y\.Z"):
        check_version(version)


def test_replaces_text_found_once(tmp_path: Path) -> None:
    file = tmp_path / "version.ts"
    file.write_text('export const VERSION = "0.0.0";\n')

    replace_once(file, '"0.0.0"', '"0.2.0"')

    assert file.read_text() == 'export const VERSION = "0.2.0";\n'


@pytest.mark.parametrize("text", ["nothing here", "0.0.0 and 0.0.0"])
def test_refuses_a_version_it_cannot_place(tmp_path: Path, text: str) -> None:
    file = tmp_path / "f"
    file.write_text(text)

    with pytest.raises(BuildError, match="once"):
        replace_once(file, "0.0.0", "0.2.0")


def test_refuses_generated_code_that_misses_an_operation(tmp_path: Path) -> None:
    (tmp_path / "partner").mkdir()
    (tmp_path / "partner" / "__init__.py").touch()
    (tmp_path / "partner" / "read_thing.py").touch()

    check_operations(tmp_path, ["read_thing"])
    with pytest.raises(BuildError, match="submit_thing"):
        check_operations(tmp_path, ["read_thing", "submit_thing"])
    with pytest.raises(BuildError, match="read_thing"):
        check_operations(tmp_path, [])
