# SPDX-License-Identifier: Apache-2.0
"""Walks the errors behind an error, and their frames."""

from types import TracebackType


def chain(error: BaseException) -> list[BaseException]:
    """The error and every one behind it, suppressed ones too."""
    found: list[BaseException] = []
    waiting: list[BaseException | None] = [error]
    while waiting:
        current = waiting.pop()
        if current is not None and current not in found:
            found.append(current)
            waiting += [current.__cause__, current.__context__]
    return found


def own_frames(tb: TracebackType | None) -> TracebackType | None:
    """Skip this suite's own frames, which hold the made-up secrets on purpose."""
    while tb and "/tests/" in tb.tb_frame.f_code.co_filename:
        tb = tb.tb_next
    return tb
