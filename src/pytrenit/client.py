"""The synchronous and asynchronous clients."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Self

from curl_cffi.requests import Response

from pytrenit.endpoints import (
    LOCATIONS_SEARCH_URL,
    MAX_SOLUTIONS_PER_PAGE,
    SITE_URL,
    TICKET_SOLUTIONS_URL,
    build_locations_search_params,
    build_solutions_payload,
)
from pytrenit.exceptions import (
    RateLimitError,
    TrenitError,
    TrenitHttpError,
    UpstreamSchemaError,
    WafBlockedError,
)
from pytrenit.models import (
    Station,
    TrainSolution,
    solutions_from_payload,
    stations_from_payload,
)
from pytrenit.transport import (
    DEFAULT_DELAY_RANGE,
    DEFAULT_TIMEOUT,
    AsyncTransport,
    SyncTransport,
    TransportConfig,
)

__all__ = ["AsyncTrenitClient", "TrenitClient"]

#: Headers of a browser opening the home page, as opposed to calling an API.
_NAVIGATION_HEADERS: dict[str, str | None] = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Origin": None,
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}


def _is_html(response: Response, text: str) -> bool:
    """Tell an HTML page apart from the JSON an API endpoint should return."""
    content_type = response.headers.get("content-type") or ""
    return "text/html" in content_type.lower() or text.lstrip().startswith("<")


def _check_status(response: Response) -> None:
    """Turn an HTTP status pytrenit cannot recover from into an error."""
    status, text = response.status_code, response.text
    if status == 429:
        raise RateLimitError.from_headers(status, response.url, text, response.headers)
    if status == 403 or _is_html(response, text):
        # The firewall answers with a 403, or with a bot-challenge page.
        raise WafBlockedError(status, response.url, text)
    if not 200 <= status < 300:
        raise TrenitHttpError(status, response.url, text)


def _decode(response: Response) -> object:
    """Return the JSON body of an API response."""
    _check_status(response)
    try:
        return response.json()
    except ValueError as exc:
        # Both the stdlib's and orjson's decode errors are ValueErrors.
        snippet = " ".join(response.text[:120].split()) or "empty body"
        raise UpstreamSchemaError(
            f"{response.url}: expected JSON, got {snippet!r}"
        ) from exc


class _BaseClient:
    """State and response handling shared by both clients.

    The subclasses add only the I/O, so the two clients cannot drift apart.
    """

    def __init__(
        self,
        *,
        proxy: str | Mapping[str, str] | None = None,
        delay_range: tuple[float, float] | None = DEFAULT_DELAY_RANGE,
        headers: Mapping[str, str | None] | None = None,
        impersonate: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        auto_warmup: bool = True,
    ) -> None:
        self.config = TransportConfig(
            headers=headers,
            impersonate=impersonate,
            proxy=proxy,
            timeout=timeout,
            delay_range=delay_range,
        )
        self.auto_warmup = auto_warmup
        self.last_search_id: str | None = None
        self.last_cart_id: str | None = None
        self._warmed_up = False

    def _claim_warmup(self) -> bool:
        """Say whether the caller should warm the session up now."""
        if self.auto_warmup and not self._warmed_up:
            self._warmed_up = True
            return True
        return False


class TrenitClient(_BaseClient):
    """Synchronous client for Trenitalia's timetables and fares.

    Each client holds one browser-impersonating session. Use it as a context
    manager, or call [`close`][pytrenit.client.TrenitClient.close] when done.

    Args:
        proxy: A proxy URL such as ``"http://user:pass@host:8080"`` or
            ``"socks5://host:1080"``, applied to every request, or a mapping
            with ``http``, ``https`` and/or ``all`` keys.
        delay_range: ``(min, max)`` seconds slept before every request. The
            default spreads requests out so they look less automated. Pass
            ``None`` to send requests without waiting.
        headers: Extra request headers. They override the defaults, and a
            value of ``None`` removes the header. A ``User-Agent`` among them
            is sent as given; without one, a desktop browser User-Agent is
            sampled for the client.
        impersonate: A curl_cffi impersonation profile for the TLS
            fingerprint, such as ``"chrome"`` or ``"safari"``. By default the
            profile closest to the User-Agent is used.
        timeout: Seconds to wait for each response.
        auto_warmup: Fetch the home page before the first search, to obtain
            session and anti-bot cookies.

    Raises:
        ValueError: If ``proxy``, ``timeout`` or ``delay_range`` is invalid.

    Attributes:
        config: The resolved User-Agent, headers, proxy and delay range this
            client sends.
        auto_warmup: Whether the first search warms the session up.
        last_search_id: Trenitalia's id of the most recent train search. It
            is ``None`` until
            [`search_solutions`][pytrenit.client.TrenitClient.search_solutions]
            succeeds.
        last_cart_id: Trenitalia's id of the shopping cart opened by the
            most recent train search, or ``None``.

    Example:
        >>> from datetime import datetime
        >>> from pytrenit import TrenitClient
        >>>
        >>> with TrenitClient() as client:
        ...     rome = next(
        ...         s for s in client.search_stations("Roma Termini")
        ...         if s.display_name == "Roma Termini"
        ...     )
        ...     trains = client.search_solutions(
        ...         rome.id, 830001700, datetime(2026, 11, 30, 8, 0)
        ...     )
        >>> trains[0].train_number, trains[0].min_price_eur
        ('9516', 85.9)
    """

    def __init__(
        self,
        *,
        proxy: str | Mapping[str, str] | None = None,
        delay_range: tuple[float, float] | None = DEFAULT_DELAY_RANGE,
        headers: Mapping[str, str | None] | None = None,
        impersonate: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        auto_warmup: bool = True,
    ) -> None:
        super().__init__(
            proxy=proxy,
            delay_range=delay_range,
            headers=headers,
            impersonate=impersonate,
            timeout=timeout,
            auto_warmup=auto_warmup,
        )
        self._transport = SyncTransport(self.config)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the HTTP session. The context manager calls this for you."""
        self._transport.close()

    def warmup(self) -> bool:
        """Fetch the home page once, to obtain session and anti-bot cookies.

        Trenitalia's website sets its anti-bot cookies on the first page
        view, and API calls that carry them from the start are less likely to
        be challenged. With ``auto_warmup``, the default, the first search
        does this by itself, at most once per client.

        Returns:
            True if the home page answered with a success status. A page the
            firewall refuses still counts as attempted, and the next request
            is sent regardless.

        Raises:
            TrenitTimeoutError: If the server did not answer within
                ``timeout``. The next search then tries the warm-up again.
            TrenitConnectionError: If no response was received. The next
                search then tries the warm-up again.
        """
        self._warmed_up = True
        try:
            response = self._transport.request(
                "GET", SITE_URL, headers=_NAVIGATION_HEADERS
            )
        except TrenitError:
            self._warmed_up = False
            raise
        return 200 <= response.status_code < 400

    def search_stations(self, query: str, limit: int = 10) -> list[Station]:
        """Search stations by name.

        Results are not ordered by how well they match: a search for
        "Termini" lists "Termini Imerese" before "Roma Termini". Match on
        [`display_name`][pytrenit.models.Station] instead of
        taking the first result.

        Args:
            query: Station name, or the start of one.
            limit: Maximum number of results.

        Returns:
            Matching stations, in Trenitalia's order.

        Raises:
            ValueError: If ``query`` is blank or ``limit`` is not positive.
            WafBlockedError: If Trenitalia's firewall refused the request.
            RateLimitError: If Trenitalia throttled the request.
            TrenitHttpError: On any other unexpected HTTP status.
            UpstreamSchemaError: If the response is not what pytrenit
                expects.
            TrenitTimeoutError: If the server did not answer within
                ``timeout``.
            TrenitConnectionError: If no response was received.
        """
        params = build_locations_search_params(query, limit)
        if self._claim_warmup():
            self.warmup()
        response = self._transport.request("GET", LOCATIONS_SEARCH_URL, params=params)
        return stations_from_payload(_decode(response))

    def search_solutions(
        self,
        origin_id: int,
        destination_id: int,
        departure_time: datetime,
        adults: int = 1,
        children: int = 0,
        frecce_only: bool = False,
        regional_only: bool = False,
        direct_only: bool = False,
        *,
        limit: int = MAX_SOLUTIONS_PER_PAGE,
        offset: int = 0,
    ) -> list[TrainSolution]:
        """Search trains from one station to another.

        Every fare on sale comes back inside its solution, so one call is
        enough to compare service classes and prices.

        Args:
            origin_id: Trenitalia's id of the departure station, as returned
                by [`search_stations`][pytrenit.client.TrenitClient.search_stations].
            destination_id: Trenitalia's id of the arrival station.
            departure_time: Earliest departure to look for. A naive datetime
                is taken as Italian local time.
            adults: Number of adult travellers, from 1 to 9.
            children: Number of child travellers, from 0 to 9.
            frecce_only: Keep only high-speed Frecciarossa, Frecciargento and
                Frecciabianca trains.
            regional_only: Keep only regional trains.
            direct_only: Keep only journeys without changes.
            limit: Number of solutions to return, from 1 to 10. Trenitalia
                ignores anything above 10.
            offset: Number of solutions to skip, to page through a day.

        Returns:
            Solutions leaving at or after ``departure_time``, soonest first,
            each with all its fares.

        Raises:
            ValueError: If any argument is out of range.
            WafBlockedError: If Trenitalia's firewall refused the request.
            RateLimitError: If Trenitalia throttled the request.
            TrenitHttpError: On any other unexpected HTTP status.
            UpstreamSchemaError: If the response is not what pytrenit
                expects.
            TrenitTimeoutError: If the server did not answer within
                ``timeout``.
            TrenitConnectionError: If no response was received.
        """
        payload = build_solutions_payload(
            origin_id=origin_id,
            destination_id=destination_id,
            departure_time=departure_time,
            adults=adults,
            children=children,
            frecce_only=frecce_only,
            regional_only=regional_only,
            direct_only=direct_only,
            limit=limit,
            offset=offset,
        )
        if self._claim_warmup():
            self.warmup()
        response = self._transport.request("POST", TICKET_SOLUTIONS_URL, json=payload)
        page = solutions_from_payload(_decode(response))
        self.last_search_id = page.search_id
        self.last_cart_id = page.cart_id
        return page.solutions


class AsyncTrenitClient(_BaseClient):
    """Asynchronous client for Trenitalia's timetables and fares.

    It has the same methods, arguments and results as
    [`TrenitClient`][pytrenit.client.TrenitClient].
    Each client holds one browser-impersonating session, bound to the event
    loop it is first used on. Use it as an async context manager, or call
    [`close`][pytrenit.client.AsyncTrenitClient.close] when done.

    Args:
        proxy: A proxy URL such as ``"http://user:pass@host:8080"`` or
            ``"socks5://host:1080"``, applied to every request, or a mapping
            with ``http``, ``https`` and/or ``all`` keys.
        delay_range: ``(min, max)`` seconds slept before every request. The
            default spreads requests out so they look less automated. Pass
            ``None`` to send requests without waiting.
        headers: Extra request headers. They override the defaults, and a
            value of ``None`` removes the header. A ``User-Agent`` among them
            is sent as given; without one, a desktop browser User-Agent is
            sampled for the client.
        impersonate: A curl_cffi impersonation profile for the TLS
            fingerprint, such as ``"chrome"`` or ``"safari"``. By default the
            profile closest to the User-Agent is used.
        timeout: Seconds to wait for each response.
        auto_warmup: Fetch the home page before the first search, to obtain
            session and anti-bot cookies.

    Raises:
        ValueError: If ``proxy``, ``timeout`` or ``delay_range`` is invalid.

    Attributes:
        config: The resolved User-Agent, headers, proxy and delay range this
            client sends.
        auto_warmup: Whether the first search warms the session up.
        last_search_id: Trenitalia's id of the most recent train search. It
            is ``None`` until
            [`search_solutions`][pytrenit.client.AsyncTrenitClient.search_solutions]
            succeeds, and with concurrent searches it is whichever finished last.
        last_cart_id: Trenitalia's id of the shopping cart opened by the
            most recent train search, or ``None``.

    Example:
        >>> from datetime import datetime
        >>> from pytrenit import AsyncTrenitClient
        >>>
        >>> async def first_train_to_milan() -> TrainSolution:
        ...     async with AsyncTrenitClient() as client:
        ...         solutions = await client.search_solutions(
        ...             830008409, 830001700, datetime(2026, 11, 30, 8, 0)
        ...         )
        ...         return solutions[0]
    """

    def __init__(
        self,
        *,
        proxy: str | Mapping[str, str] | None = None,
        delay_range: tuple[float, float] | None = DEFAULT_DELAY_RANGE,
        headers: Mapping[str, str | None] | None = None,
        impersonate: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        auto_warmup: bool = True,
    ) -> None:
        super().__init__(
            proxy=proxy,
            delay_range=delay_range,
            headers=headers,
            impersonate=impersonate,
            timeout=timeout,
            auto_warmup=auto_warmup,
        )
        self._transport = AsyncTransport(self.config)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the HTTP session. The context manager calls this for you."""
        await self._transport.close()

    async def warmup(self) -> bool:
        """Fetch the home page once, to obtain session and anti-bot cookies.

        This is the asynchronous counterpart of
        [`TrenitClient.warmup`][pytrenit.client.TrenitClient.warmup].

        Returns:
            True if the home page answered with a success status. A page the
            firewall refuses still counts as attempted, and the next request
            is sent regardless.

        Raises:
            TrenitTimeoutError: If the server did not answer within
                ``timeout``. The next search then tries the warm-up again.
            TrenitConnectionError: If no response was received. The next
                search then tries the warm-up again.
        """
        self._warmed_up = True
        try:
            response = await self._transport.request(
                "GET", SITE_URL, headers=_NAVIGATION_HEADERS
            )
        except TrenitError:
            self._warmed_up = False
            raise
        return 200 <= response.status_code < 400

    async def search_stations(self, query: str, limit: int = 10) -> list[Station]:
        """Search stations by name.

        This is the asynchronous counterpart of
        [`TrenitClient.search_stations`][pytrenit.client.TrenitClient.search_stations].

        Args:
            query: Station name, or the start of one.
            limit: Maximum number of results.

        Returns:
            Matching stations, in Trenitalia's order.

        Raises:
            ValueError: If ``query`` is blank or ``limit`` is not positive.
            WafBlockedError: If Trenitalia's firewall refused the request.
            RateLimitError: If Trenitalia throttled the request.
            TrenitHttpError: On any other unexpected HTTP status.
            UpstreamSchemaError: If the response is not what pytrenit
                expects.
            TrenitTimeoutError: If the server did not answer within
                ``timeout``.
            TrenitConnectionError: If no response was received.
        """
        params = build_locations_search_params(query, limit)
        if self._claim_warmup():
            await self.warmup()
        response = await self._transport.request(
            "GET", LOCATIONS_SEARCH_URL, params=params
        )
        return stations_from_payload(_decode(response))

    async def search_solutions(
        self,
        origin_id: int,
        destination_id: int,
        departure_time: datetime,
        adults: int = 1,
        children: int = 0,
        frecce_only: bool = False,
        regional_only: bool = False,
        direct_only: bool = False,
        *,
        limit: int = MAX_SOLUTIONS_PER_PAGE,
        offset: int = 0,
    ) -> list[TrainSolution]:
        """Search trains from one station to another.

        This is the asynchronous counterpart of
        [`TrenitClient.search_solutions`][TrenitClient.search_solutions].

        Args:
            origin_id: Trenitalia's id of the departure station, as returned
                by [`search_stations`][search_stations].
            destination_id: Trenitalia's id of the arrival station.
            departure_time: Earliest departure to look for. A naive datetime
                is taken as Italian local time.
            adults: Number of adult travellers, from 1 to 9.
            children: Number of child travellers, from 0 to 9.
            frecce_only: Keep only high-speed Frecciarossa, Frecciargento and
                Frecciabianca trains.
            regional_only: Keep only regional trains.
            direct_only: Keep only journeys without changes.
            limit: Number of solutions to return, from 1 to 10. Trenitalia
                ignores anything above 10.
            offset: Number of solutions to skip, to page through a day.

        Returns:
            Solutions leaving at or after ``departure_time``, soonest first,
            each with all its fares.

        Raises:
            ValueError: If any argument is out of range.
            WafBlockedError: If Trenitalia's firewall refused the request.
            RateLimitError: If Trenitalia throttled the request.
            TrenitHttpError: On any other unexpected HTTP status.
            UpstreamSchemaError: If the response is not what pytrenit
                expects.
            TrenitTimeoutError: If the server did not answer within
                ``timeout``.
            TrenitConnectionError: If no response was received.
        """
        payload = build_solutions_payload(
            origin_id=origin_id,
            destination_id=destination_id,
            departure_time=departure_time,
            adults=adults,
            children=children,
            frecce_only=frecce_only,
            regional_only=regional_only,
            direct_only=direct_only,
            limit=limit,
            offset=offset,
        )
        if self._claim_warmup():
            await self.warmup()
        response = await self._transport.request(
            "POST", TICKET_SOLUTIONS_URL, json=payload
        )
        page = solutions_from_payload(_decode(response))
        self.last_search_id = page.search_id
        self.last_cart_id = page.cart_id
        return page.solutions
