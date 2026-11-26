"""Typed Python client for Trenitalia's le Frecce web API.

Example:
    >>> from datetime import datetime
    >>> from pytrenit import TrenitClient
    >>>
    >>> with TrenitClient() as client:
    ...     trains = client.search_solutions(
    ...         830008409, 830001700, datetime(2026, 12, 20, 8, 0)
    ...     )
    >>> trains[0].min_price_eur
    85.9
"""

from importlib import metadata

from pytrenit.client import AsyncTrenitClient, TrenitClient
from pytrenit.exceptions import (
    RateLimitError,
    TrenitConnectionError,
    TrenitError,
    TrenitHttpError,
    TrenitTimeoutError,
    UpstreamSchemaError,
    WafBlockedError,
)
from pytrenit.models import FareOffer, Station, TrainSolution

try:
    __version__ = metadata.version("pytrenit")
except metadata.PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0.0.0"

__all__ = [
    "AsyncTrenitClient",
    "FareOffer",
    "RateLimitError",
    "Station",
    "TrainSolution",
    "TrenitClient",
    "TrenitConnectionError",
    "TrenitError",
    "TrenitHttpError",
    "TrenitTimeoutError",
    "UpstreamSchemaError",
    "WafBlockedError",
    "__version__",
]
