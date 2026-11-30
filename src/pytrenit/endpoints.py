"""Trenitalia's website BFF: endpoint URLs, request payloads and datetime format.

Everything that knows about the API's wire format lives here, so that a
change on Trenitalia's side has one place to be fixed.
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__all__ = [
    "LOCATIONS_SEARCH_URL",
    "MAX_SOLUTIONS_PER_PAGE",
    "SITE_URL",
    "TICKET_SOLUTIONS_URL",
    "build_locations_search_params",
    "build_solutions_payload",
    "italy_timezone",
    "to_italy",
]

#: Home page of the le Frecce website. A GET to it obtains the first session
#: and anti-bot cookies.
SITE_URL = "https://www.lefrecce.it"

_BFF_BASE_URL = f"{SITE_URL}/Channels.Website.BFF.WEB/website"

#: Station search endpoint.
LOCATIONS_SEARCH_URL = f"{_BFF_BASE_URL}/locations/search"

#: Train search endpoint.
TICKET_SOLUTIONS_URL = f"{_BFF_BASE_URL}/ticket/solutions"

#: The API silently ignores a larger ``limit``. Page with ``offset`` instead.
MAX_SOLUTIONS_PER_PAGE = 10

_MAX_TRAVELLERS = 9


@lru_cache(maxsize=1)
def italy_timezone() -> ZoneInfo:
    """Return the time zone Trenitalia reports and expects times in.

    Raises:
        RuntimeError: If the system has no IANA time zone database. On
            Windows that means the ``tzdata`` package is missing.
    """
    try:
        return ZoneInfo("Europe/Rome")
    except ZoneInfoNotFoundError as exc:
        raise RuntimeError(
            "pytrenit needs the IANA time zone database to interpret"
            " Trenitalia's times. Install the 'tzdata' package."
        ) from exc


def to_italy(moment: datetime) -> datetime:
    """Return a datetime expressed in Italian local time.

    A naive datetime is taken to be Italian local time, which is also how
    Trenitalia reads a bare time. An aware datetime is converted.

    Args:
        moment: The datetime to convert.

    Returns:
        The same instant with a ``Europe/Rome`` offset.
    """
    if moment.tzinfo is None:
        return moment.replace(tzinfo=italy_timezone())
    return moment.astimezone(italy_timezone())


def build_locations_search_params(query: str, limit: int = 10) -> dict[str, str]:
    """Build the query parameters of a station search.

    Args:
        query: Station name, or the start of one.
        limit: Maximum number of results.

    Returns:
        Query parameters, with every value as a string.

    Raises:
        ValueError: If ``query`` is blank or ``limit`` is not positive.
    """
    if not query.strip():
        raise ValueError("query must not be blank")
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}")
    return {"name": query, "limit": str(limit)}


def build_solutions_payload(
    *,
    origin_id: int,
    destination_id: int,
    departure_time: datetime,
    adults: int = 1,
    children: int = 0,
    frecce_only: bool = False,
    regional_only: bool = False,
    direct_only: bool = False,
    limit: int = MAX_SOLUTIONS_PER_PAGE,
    offset: int = 0,
) -> dict[str, Any]:
    """Build the JSON body of a train search.

    Args:
        origin_id: Trenitalia's id of the departure station.
        destination_id: Trenitalia's id of the arrival station.
        departure_time: Earliest departure to look for. A naive datetime is
            taken as Italian local time.
        adults: Number of adult travellers, from 1 to 9.
        children: Number of child travellers, from 0 to 9.
        frecce_only: Keep only high-speed Frecciarossa, Frecciargento and
            Frecciabianca trains.
        regional_only: Keep only regional trains.
        direct_only: Keep only journeys without changes.
        limit: Number of solutions in the page, from 1 to 10.
        offset: Index of the first solution in the page, for paging.

    Returns:
        The request body, ready to be sent as JSON.

    Raises:
        ValueError: If any argument is out of range.
    """
    if not 1 <= adults <= _MAX_TRAVELLERS:
        raise ValueError(
            f"adults must be between 1 and {_MAX_TRAVELLERS}, got {adults}"
        )
    if not 0 <= children <= _MAX_TRAVELLERS:
        raise ValueError(
            f"children must be between 0 and {_MAX_TRAVELLERS}, got {children}"
        )
    if not 1 <= limit <= MAX_SOLUTIONS_PER_PAGE:
        raise ValueError(
            f"limit must be between 1 and {MAX_SOLUTIONS_PER_PAGE}, got {limit};"
            " page through more results with offset"
        )
    if offset < 0:
        raise ValueError(f"offset must not be negative, got {offset}")

    criteria: dict[str, Any] = {
        "frecceOnly": frecce_only,
        "regionalOnly": regional_only,
        "noChanges": direct_only,
        "order": "DEPARTURE_DATE",
        "limit": limit,
        "offset": offset,
        # Sent by the website; pytrenit exposes no option for either.
        "intercityOnly": False,
        "tourismOnly": False,
    }
    return {
        "departureLocationId": int(origin_id),
        "arrivalLocationId": int(destination_id),
        "departureTime": to_italy(departure_time).isoformat(timespec="milliseconds"),
        "adults": int(adults),
        "children": int(children),
        "criteria": criteria,
        "advancedSearchRequest": {"bestFare": False, "bikeFilter": False},
    }
