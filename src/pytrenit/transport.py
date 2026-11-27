"""HTTP sessions with browser impersonation, User-Agent rotation and polite jitter.

This module holds everything that sits between a client method and the network:

- [`TransportConfig`][pytrenit.transport.TransportConfig] resolves, without
  doing any I/O, which User-Agent, TLS profile, headers, proxy and delay a
  client uses.
- [`SyncTransport`][pytrenit.transport.SyncTransport] and
  [`AsyncTransport`][pytrenit.transport.AsyncTransport] own the underlying
  ``curl_cffi`` session and send every request through it.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import re
import time
from collections.abc import Callable, Mapping
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Self, cast

from curl_cffi.requests import AsyncSession, ProxySpec, Response, Session
from curl_cffi.requests.exceptions import (
    ImpersonateError,
    RequestException,
    Timeout,
)
from fake_useragent import UserAgent

from pytrenit.exceptions import TrenitConnectionError, TrenitTimeoutError

if TYPE_CHECKING:
    from curl_cffi.requests.session import HttpMethod

__all__ = [
    "DEFAULT_DELAY_RANGE",
    "DEFAULT_HEADERS",
    "DEFAULT_TIMEOUT",
    "AsyncTransport",
    "SyncTransport",
    "TransportConfig",
    "client_hints_for",
    "impersonate_profile_for",
    "normalize_proxy",
]

_logger = logging.getLogger("pytrenit.transport")

#: Seconds to wait for a response unless the caller sets ``timeout``.
DEFAULT_TIMEOUT = 15.0

#: Default pre-request delay range, in seconds.
DEFAULT_DELAY_RANGE: tuple[float, float] | None = (0.10, 0.90)

#: Headers of a same-origin API call made by the le Frecce website in a desktop
#: browser. Insertion order is the order in which they are sent.
DEFAULT_HEADERS: Mapping[str, str] = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
    "Origin": "https://www.lefrecce.it",
    "Referer": "https://www.lefrecce.it/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
}

#: Order in which Chrome sends the headers pytrenit sets, as far as it is
#: stable across requests.
_HEADER_ORDER: tuple[str, ...] = (
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
    "User-Agent",
    "Accept",
    "Origin",
    "Referer",
    "Sec-Fetch-Dest",
    "Sec-Fetch-Mode",
    "Sec-Fetch-Site",
    "Accept-Language",
)
_WIRE_NAME: Mapping[str, str] = {name.lower(): name for name in _HEADER_ORDER}
_HEADER_RANK: Mapping[str, int] = {
    name.lower(): rank for rank, name in enumerate(_HEADER_ORDER)
}

#: Browser families and operating systems sampled from the User-Agent catalogue.
_UA_FAMILIES = ("Chrome", "Edge", "Safari")
_UA_DESKTOP_SYSTEMS = ("Windows", "Mac OS X", "Linux")

#: Used only when the User-Agent catalogue cannot be loaded.
_FALLBACK_USER_AGENTS: tuple[str, ...] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like"
    " Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like"
    " Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"
    " (KHTML, like Gecko) Version/18.0 Safari/605.1.15",
)

_CHROME_VERSION = re.compile(r"(?:Chrome|CriOS)/(\d+)")
_EDGE_VERSION = re.compile(r"Edg(?:A|iOS)?/(\d+)")
# iPhone and iPad come before "Mac OS X" because their User-Agent strings
# contain the words "like Mac OS X".
_UA_PLATFORMS: tuple[tuple[str, str], ...] = (
    ("Windows", "Windows"),
    ("iPhone", "iOS"),
    ("iPad", "iOS"),
    ("Android", "Android"),
    ("Mac OS X", "macOS"),
    ("CrOS", "Chrome OS"),
)
_PROXY_KEYS = frozenset({"http", "https", "all"})


def impersonate_profile_for(user_agent: str) -> str:
    """Pick the curl_cffi impersonation profile closest to a User-Agent string.

    Args:
        user_agent: A User-Agent string.

    Returns:
        A curl_cffi ``impersonate`` alias. Edge is reported as ``chrome``
        because Edge is Chromium-based and shares its TLS fingerprint, and
        every iOS browser as ``safari_ios`` because all of them use Apple's
        networking stack. ``chrome`` is returned for a string that names no
        browser pytrenit recognises.
    """
    if "iPhone" in user_agent or "iPad" in user_agent:
        return "safari_ios"
    if _EDGE_VERSION.search(user_agent) or _CHROME_VERSION.search(user_agent):
        return "chrome_android" if "Android" in user_agent else "chrome"
    if "Firefox/" in user_agent or "FxiOS/" in user_agent:
        return "firefox"
    if "Safari/" in user_agent:
        return "safari"
    return "chrome"


def _ua_platform(user_agent: str) -> str | None:
    """Read the OS a User-Agent string reports, in client-hint spelling."""
    for token, platform in _UA_PLATFORMS:
        if token in user_agent:
            return platform
    if "X11" in user_agent or "Linux" in user_agent:
        return "Linux"
    return None


def client_hints_for(user_agent: str) -> dict[str, str]:
    """Derive Chromium's client hints from a User-Agent string.

    Chrome and Edge send ``sec-ch-ua``, ``sec-ch-ua-mobile`` and
    ``sec-ch-ua-platform`` on every request, so a request that carries their
    User-Agent without them stands out.

    The brand, major version and platform are read from the User-Agent. The
    third, deliberately garbled brand entry is a fixed plausible value:
    Chromium varies it per version and pytrenit does not reproduce that.

    Args:
        user_agent: A User-Agent string.

    Returns:
        The client-hint headers, or an empty dict for a User-Agent that is
        neither Chrome nor Edge, or whose version cannot be read.
    """
    edge = _EDGE_VERSION.search(user_agent)
    chrome = _CHROME_VERSION.search(user_agent)
    if edge is not None:
        version = edge.group(1)
        brands = f'"Chromium";v="{version}", "Microsoft Edge";v="{version}"'
    elif chrome is not None:
        version = chrome.group(1)
        brands = f'"Google Chrome";v="{version}", "Chromium";v="{version}"'
    else:
        return {}

    mobile = "iPhone" in user_agent or (
        "Android" in user_agent and "Mobile" in user_agent
    )
    hints = {
        "sec-ch-ua": f'{brands}, "Not?A_Brand";v="99"',
        "sec-ch-ua-mobile": "?1" if mobile else "?0",
    }
    platform = _ua_platform(user_agent)
    if platform is not None:
        hints["sec-ch-ua-platform"] = f'"{platform}"'
    return hints


@lru_cache(maxsize=1)
def _warn_catalogue_unavailable() -> None:
    _logger.warning(
        "The fake-useragent catalogue could not be loaded; falling back to the"
        " built-in User-Agent list, so User-Agents rotate between three values"
        " only."
    )


@lru_cache(maxsize=1)
def _user_agent_catalogue() -> UserAgent | None:
    """Load the desktop slice of the User-Agent catalogue, or ``None``."""
    try:
        catalogue = UserAgent(
            browsers=_UA_FAMILIES, os=_UA_DESKTOP_SYSTEMS, platforms="desktop"
        )
        # fake-useragent answers with one fixed string when nothing matches.
        if catalogue.getRandom["useragent"] == catalogue.fallback:
            return None
    except Exception:
        return None
    return catalogue


def _sample_user_agent(rng: random.Random) -> str:
    """Return one desktop Chrome, Edge or Safari User-Agent."""
    catalogue = _user_agent_catalogue()
    if catalogue is not None:
        return str(catalogue.getRandom["useragent"])
    _warn_catalogue_unavailable()
    return rng.choice(_FALLBACK_USER_AGENTS)


def _find_header(
    headers: Mapping[str, str | None], name: str
) -> tuple[bool, str | None]:
    """Look a header up case-insensitively; the last spelling of a name wins."""
    found: tuple[bool, str | None] = (False, None)
    for key, value in headers.items():
        if key.lower() == name:
            found = (True, value)
    return found


def _merge_headers(
    user_headers: Mapping[str, str | None], user_agent: str | None
) -> dict[str, str]:
    """Combine default and user headers; user values win, ``None`` removes one.

    Returns:
        Headers in browser order. Names pytrenit knows are spelled as browsers
        spell them on the wire; any other keeps the caller's spelling.
    """
    values: dict[str, str | None] = {}
    casing: dict[str, str] = {}
    sources: tuple[Mapping[str, str | None], ...] = (
        DEFAULT_HEADERS,
        client_hints_for(user_agent or ""),
        {"User-Agent": user_agent},
        user_headers,
    )
    for source in sources:
        for key, value in source.items():
            low = key.lower()
            casing.setdefault(low, key)
            values[low] = value
    merged = {
        _WIRE_NAME.get(low, casing[low]): value
        for low, value in values.items()
        if value is not None
    }
    return dict(
        sorted(
            merged.items(),
            key=lambda item: _HEADER_RANK.get(item[0].lower(), len(_HEADER_ORDER)),
        )
    )


def normalize_proxy(proxy: str | Mapping[str, str] | None) -> ProxySpec | None:
    """Bring a proxy setting into the form curl_cffi expects.

    Args:
        proxy: A proxy URL such as ``http://user:pass@host:8080`` or
            ``socks5://host:1080``, or a mapping with any of the keys
            ``http``, ``https`` and ``all``.

    Returns:
        ``None`` when no proxy is configured, otherwise a mapping of URL
        schemes to proxy URLs. A URL given as a string applies to both ``http``
        and ``https``.

    Raises:
        ValueError: If the proxy is an empty string, or a mapping with keys
            other than ``http``, ``https`` and ``all``.
    """
    if proxy is None:
        return None
    if isinstance(proxy, str):
        if not proxy.strip():
            raise ValueError("proxy must not be an empty string")
        return {"http": proxy, "https": proxy}
    unexpected = sorted(key for key in proxy if key.lower() not in _PROXY_KEYS)
    if unexpected:
        raise ValueError(
            f"proxy mapping has unsupported keys {unexpected};"
            " use 'http', 'https' or 'all'"
        )
    normalized = cast("ProxySpec", {key.lower(): value for key, value in proxy.items()})
    return normalized or None


def _validate_delay_range(
    delay_range: tuple[float, float] | None,
) -> tuple[float, float] | None:
    if delay_range is None:
        return None
    try:
        low, high = (float(value) for value in delay_range)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"delay_range must be a (min, max) pair of seconds, got {delay_range!r}"
        ) from exc
    if not (math.isfinite(low) and math.isfinite(high) and 0 <= low <= high):
        raise ValueError(
            f"delay_range must satisfy 0 <= min <= max, got {delay_range!r}"
        )
    return low, high


def _session_kwargs(config: TransportConfig) -> dict[str, Any]:
    """Keyword arguments for the underlying ``curl_cffi`` session."""
    return {
        "headers": config.headers,
        "impersonate": config.impersonate,
        "proxies": config.proxies,
        "timeout": config.timeout,
        # Send only the headers resolved in TransportConfig. curl_cffi's own
        # defaults describe a different browser build and platform than the
        # User-Agent being sent.
        "default_headers": False,
    }


def _translate_error(exc: RequestException, url: str, timeout: float) -> Exception:
    """Turn a ``curl_cffi`` failure into the pytrenit error that describes it."""
    if isinstance(exc, ImpersonateError):
        return ValueError(str(exc))
    if isinstance(exc, Timeout):
        return TrenitTimeoutError(
            f"Request to {url} timed out after {timeout:g}s: {exc}", url=url
        )
    return TrenitConnectionError(f"Request to {url} failed: {exc}", url=url)


class TransportConfig:
    """Settings shared by the synchronous and asynchronous transports.

    Everything is resolved once, in the constructor and without any network
    access, so a misconfigured client fails before it sends anything.

    Args:
        headers: Extra request headers. Their values always win over the
            defaults, compared case-insensitively, and a value of ``None``
            removes the header. A ``User-Agent`` among them is sent exactly as
            given; without one, a desktop browser User-Agent is sampled.
        impersonate: A curl_cffi impersonation profile. By default the profile
            closest to the resolved User-Agent is used.
        proxy: A proxy URL, applied to both ``http`` and ``https``, or a
            mapping with ``http``, ``https`` and/or ``all`` keys.
        timeout: Seconds to wait for a response.
        delay_range: ``(min, max)`` seconds slept before every request, or
            ``None`` to send requests without waiting.
        rng: Source of randomness for the User-Agent and the delays. Pass a
            seeded ``random.Random`` to make both reproducible.

    Raises:
        ValueError: If ``proxy``, ``timeout`` or ``delay_range`` is invalid.

    Attributes:
        user_agent: The User-Agent that will be sent, or ``None`` when the
            caller removed the header.
        impersonate: The curl_cffi profile used for the TLS and HTTP/2
            fingerprint.
        headers: Every header that will be sent, in the order they are sent.
        proxies: The normalized proxy mapping, or ``None``.
        timeout: Seconds to wait for a response.
        delay_range: The validated delay range, or ``None``.
    """

    def __init__(
        self,
        *,
        headers: Mapping[str, str | None] | None = None,
        impersonate: str | None = None,
        proxy: str | Mapping[str, str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        delay_range: tuple[float, float] | None = DEFAULT_DELAY_RANGE,
        rng: random.Random | None = None,
    ) -> None:
        proxies = normalize_proxy(proxy)
        seconds = float(timeout)
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError(
                f"timeout must be a positive number of seconds, got {timeout!r}"
            )
        validated_delay = _validate_delay_range(delay_range)

        user_headers: Mapping[str, str | None] = headers or {}
        has_user_agent, supplied = _find_header(user_headers, "user-agent")
        self._rng = rng if rng is not None else random.Random()
        self.user_agent: str | None = (
            supplied if has_user_agent else _sample_user_agent(self._rng)
        )
        self.impersonate: str = impersonate or impersonate_profile_for(
            self.user_agent or ""
        )
        self.headers: dict[str, str] = _merge_headers(user_headers, self.user_agent)
        self.proxies: ProxySpec | None = proxies
        self.timeout: float = seconds
        self.delay_range: tuple[float, float] | None = validated_delay

    def draw_delay(self) -> float:
        """Return how long to sleep before the next request, in seconds.

        The delay is rounded to 0.01 s and never exceeds the upper bound of
        ``delay_range``. It is ``0.0`` when ``delay_range`` is ``None``.
        """
        if self.delay_range is None:
            return 0.0
        low, high = self.delay_range
        return min(round(self._rng.uniform(low, high), 2), high)


class SyncTransport:
    """Synchronous HTTP transport backed by one impersonated ``curl_cffi`` session.

    The session is created on first use, so constructing the transport opens
    no connection. Use it as a context manager, or call
    [`close`][pytrenit.transport.SyncTransport.close].
    """

    #: Creates the underlying session. Tests replace it with a stand-in.
    session_factory: Callable[..., Session[Response]] = Session

    def __init__(self, config: TransportConfig) -> None:
        self.config = config
        self._session: Session[Response] | None = None

    @property
    def session(self) -> Session[Response]:
        """The underlying session, created on first use."""
        if self._session is None:
            self._session = self.session_factory(**_session_kwargs(self.config))
        return self._session

    def request(
        self,
        method: HttpMethod,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | list[Any] | None = None,
        headers: Mapping[str, str | None] | None = None,
    ) -> Response:
        """Sleep for the configured jitter, then send one request.

        Args:
            method: HTTP method, such as ``"GET"``.
            url: Absolute URL of the endpoint.
            params: Query parameters.
            json: Request body, sent as JSON.
            headers: Extra headers for this request only. They are merged
                over the session's, and a value of ``None`` removes the
                header.

        Returns:
            The response, whatever its status.

        Raises:
            TrenitTimeoutError: If the server or proxy does not answer in time.
            TrenitConnectionError: If no response is received at all.
            ValueError: If ``impersonate`` names a profile curl_cffi lacks.
        """
        if delay := self.config.draw_delay():
            time.sleep(delay)
        try:
            return self.session.request(
                method, url, params=params, json=json, headers=headers
            )
        except RequestException as exc:
            raise _translate_error(exc, url, self.config.timeout) from exc

    def close(self) -> None:
        """Close the underlying session, if one was created."""
        if self._session is not None:
            self._session.close()
            self._session = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


class AsyncTransport:
    """Asynchronous HTTP transport backed by one impersonated ``curl_cffi`` session.

    The session is created on first use and bound to the event loop that is
    running at that moment. If a later request runs on a different loop, the
    session is rebuilt for it. Use it as an async context manager, or call
    [`close`][pytrenit.transport.AsyncTransport.close] from the loop you last
    used it on; a session left behind on another loop is dropped rather than
    closed.
    """

    #: Creates the underlying session. Tests replace it with a stand-in.
    session_factory: Callable[..., AsyncSession[Response]] = AsyncSession

    def __init__(self, config: TransportConfig) -> None:
        self.config = config
        self._session: AsyncSession[Response] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _current_session(self) -> AsyncSession[Response]:
        """The session for the running loop, rebuilt if the loop changed."""
        loop = asyncio.get_running_loop()
        if self._session is None or self._loop is not loop:
            self._session = self.session_factory(**_session_kwargs(self.config))
            self._loop = loop
        return self._session

    async def request(
        self,
        method: HttpMethod,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | list[Any] | None = None,
        headers: Mapping[str, str | None] | None = None,
    ) -> Response:
        """Sleep for the configured jitter, then send one request.

        Args and returns are those of
        [`SyncTransport.request`][pytrenit.transport.SyncTransport.request].
        """
        if delay := self.config.draw_delay():
            await asyncio.sleep(delay)
        try:
            return await self._current_session().request(
                method, url, params=params, json=json, headers=headers
            )
        except RequestException as exc:
            raise _translate_error(exc, url, self.config.timeout) from exc

    async def close(self) -> None:
        """Close the underlying session, if it belongs to the running loop."""
        session, loop, self._session, self._loop = (
            self._session,
            self._loop,
            None,
            None,
        )
        if session is not None and loop is asyncio.get_running_loop():
            await session.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()
