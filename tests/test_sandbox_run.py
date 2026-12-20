# SPDX-License-Identifier: Apache-2.0
"""Reading what the sandbox's setup step prints."""

import pytest

from sandbox.run import SandboxError, read_settings

LOG = """
  Applying webhooks.0007_webhook_test_events... OK
Seeded the OPEN partner sandbox.
Base URL:       http://localhost:8000
client_id:      made-up-client
client_secret:  made-up-secret
Event code:     E-DDDD-DDDD
Players (platform player ID, OPEN Code, sign-in email, made-up name):
  sandbox-player-1  P-AAAA-AAAA  sandbox-player-1@sandbox.invalid   Avery Example
  sandbox-player-2  P-BBBB-BBBB  sandbox-player-2@sandbox.invalid   Blake Sample
  sandbox-player-10 P-CCCC-CCCC  sandbox-player-10@sandbox.invalid  Morgan Quietly
"""


def test_reads_the_credentials_and_the_players() -> None:
    settings = read_settings(LOG)

    assert (settings.client_id, settings.client_secret) == ("made-up-client", "made-up-secret")
    assert settings.event == "E-DDDD-DDDD"
    assert settings.players == {1: "P-AAAA-AAAA", 2: "P-BBBB-BBBB", 10: "P-CCCC-CCCC"}


@pytest.mark.parametrize("missing", ["client_id", "client_secret", "Event code", "sandbox-player"])
def test_refuses_a_log_that_misses_something(missing: str) -> None:
    log = "\n".join(line for line in LOG.splitlines() if missing not in line)

    with pytest.raises(SandboxError):
        read_settings(log)
