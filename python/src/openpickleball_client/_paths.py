# SPDX-License-Identifier: Apache-2.0
"""Puts a value into a path, as one part of it."""

from urllib.parse import quote


def path_value(value: object) -> str:
    text = str(value)
    # These do not stand for themselves in a URL, so the request would go to
    # another operation.
    if text in ("", ".", ".."):
        raise ValueError("A value in the path must not be empty, '.', or '..'.")
    return quote(text, safe="")
