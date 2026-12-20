# SPDX-License-Identifier: Apache-2.0
"""Client for the OPEN partner API.

Make an OpenClient, then pass it to a call in ``openpickleball_client.api``.
Use it on a server only: never put the client secret in a browser or an app.
"""

from ._client import OpenClient
from ._errors import OpenError, OpenFieldError, OpenRateLimitError
from ._version import __version__

__all__ = ["OpenClient", "OpenError", "OpenFieldError", "OpenRateLimitError", "__version__"]
