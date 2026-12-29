# SPDX-License-Identifier: Apache-2.0
"""What the three READMEs tell partners about the ratings the API serves today."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
READMES = ["README.md", "python/README.md", "typescript/README.md"]

# The words agreed in openpickleball/partner-docs#49. Change them there first.
NOTICE = (
    "No official OPEN rating is live. Pilot ratings are unofficial and can change. "
    "Confirmed matches sent during the pilot carry over and count toward official ratings. "
    "Sandbox matches never do."
)


@pytest.mark.parametrize("readme", READMES)
def test_the_readme_holds_the_pilot_notice(readme: str) -> None:
    assert NOTICE in (ROOT / readme).read_text(encoding="utf-8")


@pytest.mark.parametrize("readme", READMES)
def test_the_readme_does_not_say_demonstration_rating(readme: str) -> None:
    assert "demonstration rating" not in (ROOT / readme).read_text(encoding="utf-8").lower()
