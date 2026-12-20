# SPDX-License-Identifier: Apache-2.0
"""Generates and builds both client packages from a released document.

Everything is built in a temporary copy, so nothing generated lands in the
checkout unless --in-place asks for it.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

from tools import operations
from tools.prepare import DocumentError, operation_ids, prepare

ROOT = Path(__file__).resolve().parent.parent
# The version both packages carry in the checkout.
UNRELEASED = "0.0.0"
# npm refuses a leading zero, so a version must not have one.
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
PYTHON_PACKAGE = Path("src/openpickleball_client")
GENERATED_PYTHON = ("api", "models", "types.py")
GENERATED_TYPESCRIPT = Path("src/schema.ts")
# Left out of the copy that is built: local caches and earlier output.
SKIPPED = shutil.ignore_patterns(
    "node_modules", "dist", "__pycache__", ".*_cache", ".venv", *GENERATED_PYTHON, "schema.ts"
)


class BuildError(RuntimeError):
    """The packages cannot be built."""


def check_version(version: str) -> str:
    if not VERSION.fullmatch(version):
        raise BuildError(f"{version!r} is not a version like X.Y.Z without leading zeros.")
    return version


def replace_once(file: Path, old: str, new: str) -> None:
    text = file.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise BuildError(f"{file.name} must hold {old} exactly once.")
    file.write_text(text.replace(old, new), encoding="utf-8")


def check_operations(api: Path, expected: Iterable[str]) -> None:
    """The generator skips what it cannot read, so compare names, not exit codes."""
    found = {file.stem for file in api.glob("*/*.py") if file.stem != "__init__"}
    different = sorted(found ^ set(expected))
    if different:
        raise BuildError(f"The generated calls differ from the document: {', '.join(different)}")


def run(command: list[str], cwd: Path) -> None:
    # The generator starts ruff by name: use the locked one beside this Python.
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])
    subprocess.run(command, cwd=cwd, env={**os.environ, "PATH": path}, check=True)


def generate_python(prepared: Path, project: Path) -> None:
    """Write the generated code into the Python project's package."""
    package = project / PYTHON_PACKAGE
    with tempfile.TemporaryDirectory() as scratch:
        output = Path(scratch) / "generated"
        run(
            [
                *(sys.executable, "-m", "openapi_python_client", "generate"),
                *("--path", str(prepared), "--output-path", str(output), "--meta", "none"),
                *("--config", str(project / "generator.yaml")),
                *("--custom-template-path", str(project / "templates")),
                "--fail-on-warning",
            ],
            cwd=Path(scratch),
        )
        check_operations(output / "api", operation_ids(json.loads(prepared.read_text("utf-8"))))
        for name in GENERATED_PYTHON:
            target = package / name
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
            shutil.move(output / name, target)


def generate_typescript(prepared: Path, project: Path) -> None:
    """Write the generated types into the TypeScript project."""
    tool = project / "node_modules/.bin/openapi-typescript"
    command = [str(tool), str(prepared), "--output", str(GENERATED_TYPESCRIPT)]
    # Otherwise a request type demands every field that has a default.
    run([*command, "--default-non-nullable", "false"], cwd=project)


def build_python(project: Path, version: str, output: Path) -> None:
    replace_once(project / "pyproject.toml", f'version = "{UNRELEASED}"', f'version = "{version}"')
    replace_once(project / PYTHON_PACKAGE / "_version.py", f'"{UNRELEASED}"', f'"{version}"')
    # The locked Hatchling, with no build environment to download one into.
    command = [sys.executable, "-m", "hatchling", "build", "-d", str(output), "-t"]
    run([*command, "sdist"], cwd=project)
    run([*command, "wheel"], cwd=project)


def build_typescript(project: Path, version: str, output: Path) -> None:
    replace_once(project / "package.json", f'"version": "{UNRELEASED}"', f'"version": "{version}"')
    replace_once(project / "src/version.ts", f'"{UNRELEASED}"', f'"{version}"')
    run(["npm", "run", "--silent", "build"], cwd=project)
    run(["npm", "pack", "--silent", "--ignore-scripts", "--pack-destination", str(output)], project)


def write_prepared(document: Path, target: Path, *, allow_lost: bool = False) -> None:
    prepared = prepare(json.loads(document.read_text(encoding="utf-8")))
    lost = operations.compare(operation_ids(prepared)).lost
    if lost and not allow_lost:
        raise BuildError(f"The document lacks operations the clients had: {', '.join(lost)}")
    target.write_text(json.dumps(prepared, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def stage(scratch: Path) -> tuple[Path, Path]:
    """Copy both projects, and install the TypeScript one's locked packages."""
    python, typescript = scratch / "python", scratch / "typescript"
    shutil.copytree(ROOT / "python", python, ignore=SKIPPED)
    shutil.copytree(ROOT / "typescript", typescript, ignore=SKIPPED)
    run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--silent"], typescript)
    return python, typescript


def build(document: Path, version: str, output: Path) -> None:
    check_version(version)
    if output.exists() and any(output.iterdir()):
        raise BuildError(f"{output} is not empty.")
    pypi, npm = output / "pypi", output / "npm"
    with tempfile.TemporaryDirectory() as name:
        scratch = Path(name)
        prepared = scratch / "prepared.json"
        write_prepared(document, prepared)
        python, typescript = stage(scratch)
        generate_python(prepared, python)
        generate_typescript(prepared, typescript)
        pypi.mkdir(parents=True)
        npm.mkdir()
        build_python(python, version, pypi.resolve())
        build_typescript(typescript, version, npm.resolve())


def generate_in_place(document: Path) -> None:
    with tempfile.TemporaryDirectory() as name:
        prepared = Path(name) / "prepared.json"
        write_prepared(document, prepared)
        generate_python(prepared, ROOT / "python")
        if not (ROOT / "typescript/node_modules").is_dir():
            raise BuildError('Run "npm ci --ignore-scripts" in typescript/ first.')
        generate_typescript(prepared, ROOT / "typescript")


def generate_only(document: Path, output: Path) -> None:
    """Write only the generated code, to compare two versions of the tools."""
    with tempfile.TemporaryDirectory() as name:
        scratch = Path(name)
        prepared = scratch / "prepared.json"
        # The base of a pull request that drops an operation has the old list.
        write_prepared(document, prepared, allow_lost=True)
        python, typescript = stage(scratch)
        generate_python(prepared, python)
        generate_typescript(prepared, typescript)
        output.mkdir(parents=True)
        for generated in GENERATED_PYTHON:
            shutil.move(python / PYTHON_PACKAGE / generated, output / generated)
        shutil.move(typescript / GENERATED_TYPESCRIPT, output / GENERATED_TYPESCRIPT.name)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path, help="the released openapi.json")
    parser.add_argument("--version", help="the backend release's version, such as 0.2.0")
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="default: dist/")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--in-place", action="store_true", help="only generate, into this checkout (ignored by git)"
    )
    mode.add_argument(
        "--generated-only", action="store_true", help="only generate, into the output folder"
    )
    options = parser.parse_args(arguments)
    if not options.version and not (options.in_place or options.generated_only):
        parser.error("--version is required to build the packages")
    document = options.document.resolve()
    try:
        if options.in_place:
            generate_in_place(document)
        elif options.generated_only:
            generate_only(document, options.output.resolve())
        else:
            build(document, options.version, options.output.resolve())
    except (BuildError, DocumentError, subprocess.CalledProcessError) as error:
        print(f"build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
