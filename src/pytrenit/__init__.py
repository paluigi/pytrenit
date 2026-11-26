"""Typed Python client for Trenitalia's le Frecce web API."""

from importlib import metadata

from pytrenit.exceptions import (
    RateLimitError,
    TrenitConnectionError,
    TrenitError,
    TrenitHttpError,
    TrenitTimeoutError,
    UpstreamSchemaError,
    WafBlockedError,
)

try:
    __version__ = metadata.version("pytrenit")
except metadata.PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0.0.0"

__all__ = [
    "RateLimitError",
    "TrenitConnectionError",
    "TrenitError",
    "TrenitHttpError",
    "TrenitTimeoutError",
    "UpstreamSchemaError",
    "WafBlockedError",
    "__version__",
]
