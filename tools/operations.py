# SPDX-License-Identifier: Apache-2.0
"""Compares a document's partner operations with the ones the clients are known to have.

A fault in the preparation step could drop an operation, and both packages
would still build. So a missing one stops the build, and the release's
approver reads the count and the new ones. A new operation needs no edit here.
"""

import argparse
import json
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from tools.prepare import DocumentError, operation_ids, prepare

KNOWN = Path(__file__).with_name("operations.txt")


class Comparison(NamedTuple):
    lost: list[str]
    new: list[str]


def compare(found: Iterable[str]) -> Comparison:
    known = {
        line for line in KNOWN.read_text(encoding="utf-8").splitlines() if not line.startswith("#")
    }
    given = set(found)
    return Comparison(sorted(known - given), sorted(given - known))


def describe(found: list[str]) -> str:
    """One line for the release's summary."""
    lost, new = compare(found)
    parts = [f"{len(found)} operations"]
    parts += [f"{name}: {', '.join(ids)}" for name, ids in (("new", new), ("LOST", lost)) if ids]
    return "; ".join(parts)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path, help="the released openapi.json")
    options = parser.parse_args(arguments)
    try:
        prepared = prepare(json.loads(options.document.read_text(encoding="utf-8")))
    except DocumentError as error:
        print(f"operations: {error}", file=sys.stderr)
        return 1
    print(describe(operation_ids(prepared)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
