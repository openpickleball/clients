# SPDX-License-Identifier: Apache-2.0
"""The installed version, which is the backend release the client was built from."""

from importlib.metadata import version

__version__ = version("openpickleball-client")
