# SPDX-License-Identifier: Apache-2.0
"""Starts the partner sandbox of a backend release, and tests the built packages on it.

It needs Docker, uv, and Node. The sandbox runs as its own Compose project on
its own port, so it can run beside another one.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "sandbox"
COMPOSE = HERE / ".state" / "compose.yaml"
PROJECT = "open-clients-sandbox"
PORT = os.environ.get("OPEN_SANDBOX_PORT", "18000")
SOURCE = "https://raw.githubusercontent.com/openpickleball/backend"
IMAGE = "ghcr.io/openpickleball/backend"
COMMIT = re.compile(r"[0-9a-f]{40}")
# The tests of both languages share one address, so one token budget.
NORMAL_LIMITS = {"OAUTH_TOKEN_THROTTLE_PER_MINUTE": "300"}
LOW_LIMITS = {**NORMAL_LIMITS, "API_PARTNER_THROTTLE_PER_MINUTE": "2"}


class SandboxError(RuntimeError):
    """The sandbox cannot be used."""


@dataclass(frozen=True)
class Settings:
    """What the sandbox's setup step printed. Published, made-up values."""

    client_id: str
    client_secret: str
    event: str
    players: dict[int, str]


def read_settings(log: str) -> Settings:
    values = dict(re.findall(r"^(client_id|client_secret):\s+(\S+)\s*$", log, re.MULTILINE))
    players = re.findall(r"^\s*sandbox-player-(\d+)\s+(P-\S+)", log, re.MULTILINE)
    event = re.search(r"^Event code:\s+(E-\S+)\s*$", log, re.MULTILINE)
    if len(values) != 2 or not event or not players:
        raise SandboxError("The sandbox's setup step printed no credentials, Event, or players.")
    return Settings(
        values["client_id"],
        values["client_secret"],
        event[1],
        {int(number): code for number, code in players},
    )


def compose(commit: str, *arguments: str, limits: dict[str, str] | None = None) -> str:
    """Run Docker Compose on the sandbox, and return what it printed."""
    environment = {
        **os.environ,
        **(limits or NORMAL_LIMITS),
        "OPEN_SANDBOX_IMAGE": f"{IMAGE}:{commit}",
        "OPEN_SANDBOX_PORT": PORT,
    }
    files = ["-f", str(COMPOSE), "-f", str(HERE / "compose.override.yaml")]
    done = subprocess.run(
        ["docker", "compose", "-p", PROJECT, *files, *arguments],
        env=environment,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    return done.stdout


def download_compose(commit: str) -> None:
    if not COMMIT.fullmatch(commit):
        raise SandboxError("Give the release's full 40-character commit.")
    url = f"{SOURCE}/{commit}/sandbox/compose.yaml"
    with urllib.request.urlopen(url, timeout=30) as answer:  # noqa: S310 (a fixed https address)
        content = answer.read()
    COMPOSE.parent.mkdir(exist_ok=True)
    COMPOSE.write_bytes(content)


def start(commit: str, limits: dict[str, str] | None = None) -> Settings:
    compose(commit, "up", "-d", "--wait", "--quiet-pull", limits=limits)
    return read_settings(compose(commit, "logs", "--no-log-prefix", "setup"))


def stop() -> None:
    """Remove the sandbox and its data. Compose reads the image name even here."""
    compose("0" * 40, "down", "--volumes", "--remove-orphans")


def environment_for(settings: Settings, readme: Path, players: tuple[int, int]) -> dict[str, str]:
    """The names the integration guide uses, for the tests and the README's example."""
    return {
        "OPEN_BASE_URL": f"http://localhost:{PORT}",
        "CLIENT_ID": settings.client_id,
        "CLIENT_SECRET": settings.client_secret,
        "EVENT": settings.event,
        # Each language has its own two players: the same match twice is refused.
        "PLAYER": settings.players[players[0]],
        "OPPONENT": settings.players[players[1]],
        "README": str(readme),
    }


def run(command: list[str], cwd: Path, environment: dict[str, str] | None = None) -> None:
    subprocess.run(command, cwd=cwd, env={**os.environ, **(environment or {})}, check=True)


def only_file(folder: Path, pattern: str) -> Path:
    found = list(folder.glob(pattern))
    if len(found) != 1:
        raise SandboxError(f"{folder} must hold one {pattern}, not {len(found)}.")
    return found[0].resolve()


@dataclass(frozen=True)
class Packages:
    """Both packages, each installed in a folder of its own outside the repository."""

    python: Path
    typescript: Path

    @classmethod
    def install(cls, dist: Path, scratch: Path) -> "Packages":
        packages = cls(scratch / "python", scratch / "typescript")
        packages._install_python(dist)
        packages._install_typescript(dist)
        return packages

    def _install_python(self, dist: Path) -> None:
        self.python.mkdir()
        for name, python, package in (
            ("wheel", "3.13", only_file(dist / "pypi", "*.whl")),
            ("sdist", "3.11", self._built_from_source(dist)),
        ):
            run(["uv", "venv", "--quiet", "--no-project", "--python", python, name], self.python)
            interpreter = str(self.python / name / "bin/python")
            install = ["uv", "pip", "install", "--quiet", "--python", interpreter]
            run([*install, str(package), f"pytest=={version('pytest')}"], self.python)
        shutil.copy(HERE / "test_python_package.py", self.python)

    def _built_from_source(self, dist: Path) -> Path:
        """Build the source distribution as an installer would, with the locked Hatchling.

        An installer would fetch the newest build tools, which no lock file names.
        """
        source, built = self.python / "source", self.python / "built"
        with tarfile.open(only_file(dist / "pypi", "*.tar.gz")) as archive:
            archive.extractall(source, filter="data")
        command = [sys.executable, "-m", "hatchling", "build", "-t", "wheel", "-d", str(built)]
        run(command, only_file(source, "*"))
        return only_file(built, "*.whl")

    def _install_typescript(self, dist: Path) -> None:
        self.typescript.mkdir()
        wanted = json.loads((ROOT / "typescript/package.json").read_text("utf-8"))
        tools = [
            f"{name}@{wanted['devDependencies'][name]}" for name in ("typescript", "@types/node")
        ]
        (self.typescript / "package.json").write_text('{"private": true, "type": "module"}\n')
        tarball = str(only_file(dist / "npm", "*.tgz"))
        install = ["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", "--silent"]
        run([*install, tarball, *tools], self.typescript)
        shutil.copy(HERE / "package.test.ts", self.typescript)

    def test_python(self, settings: Settings, extra: dict[str, str]) -> None:
        readme = ROOT / "python/README.md"
        environment = environment_for(settings, readme, (1, 2)) | extra
        command = ["-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "test_python_package.py"]
        run([str(self.python / "wheel/bin/python"), *command], self.python, environment)
        if not extra:
            chosen = [*command, "-k", "readme or submits"]
            # Other players, since the wheel's run already sent this match.
            environment |= environment_for(settings, readme, (5, 6))
            run([str(self.python / "sdist/bin/python"), *chosen], self.python, environment)

    def test_typescript(self, settings: Settings, extra: dict[str, str]) -> None:
        if not extra:
            options = "--noEmit --strict --target es2023 --module nodenext --types node"
            run(["npx", "tsc", *options.split(), "package.test.ts"], self.typescript)
        environment = environment_for(settings, ROOT / "typescript/README.md", (3, 4)) | extra
        run(["node", "--test", "package.test.ts"], self.typescript, environment)


def test(commit: str, dist: Path) -> None:
    stop()
    try:
        with tempfile.TemporaryDirectory() as scratch:
            packages = Packages.install(dist, Path(scratch))
            for limits, extra in ((NORMAL_LIMITS, {}), (LOW_LIMITS, {"LOW_LIMITS": "1"})):
                settings = start(commit, limits)
                packages.test_python(settings, extra)
                packages.test_typescript(settings, extra)
    finally:
        stop()


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("start", "start the sandbox and print its settings"),
        ("test", "test the built packages on a fresh sandbox, then remove it"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--commit", required=True, help="the backend release's commit")
        if name == "test":
            command.add_argument("--dist", type=Path, default=ROOT / "dist")
    commands.add_parser("stop", help="remove the sandbox and its data")
    options = parser.parse_args(arguments)
    try:
        if options.command == "stop":
            stop()
            return 0
        download_compose(options.commit)
        if options.command == "test":
            test(options.commit, options.dist)
        else:
            settings = start(options.commit)
            print(f"OPEN_BASE_URL=http://localhost:{PORT}")
            print(f"CLIENT_ID={settings.client_id}\nCLIENT_SECRET={settings.client_secret}")
            print(f"EVENT={settings.event}")
            for number, code in settings.players.items():
                print(f"sandbox-player-{number}: {code}")
    except (SandboxError, OSError, subprocess.CalledProcessError) as error:
        print(f"sandbox: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
