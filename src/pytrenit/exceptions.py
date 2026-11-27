"""Exception hierarchy for pytrenit.

Every error raised by pytrenit derives from
[`TrenitError`][pytrenit.exceptions.TrenitError]::

    TrenitError
    ├── TrenitConnectionError
    │   └── TrenitTimeoutError
    ├── TrenitHttpError
    │   ├── WafBlockedError
    │   └── RateLimitError
    └── UpstreamSchemaError
"""

from __future__ import annotations

import email.utils
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Self

#: Longest slice of a response body that is echoed in an exception message.
_BODY_SNIPPET = 200


class TrenitError(Exception):
    """Base class for every error raised by pytrenit."""


class TrenitConnectionError(TrenitError):
    """A request never produced an HTTP response.

    Raised for timeouts, DNS failures, TLS errors and unreachable or refused
    proxies. The underlying ``curl_cffi`` exception is kept as ``__cause__``.

    Attributes:
        url: URL of the request that failed, when known.
    """

    def __init__(self, message: str, *, url: str | None = None) -> None:
        super().__init__(message)
        self.url: str | None = url


class TrenitTimeoutError(TrenitConnectionError):
    """The server or the proxy did not answer within the configured timeout."""


class TrenitHttpError(TrenitError):
    """Trenitalia answered with an HTTP status pytrenit cannot recover from.

    Attributes:
        status_code: HTTP status code of the response.
        url: URL of the request.
        response_text: Body of the response, unmodified.
    """

    def __init__(
        self,
        status_code: int,
        url: str,
        response_text: str,
        message: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.url = url
        self.response_text = response_text
        super().__init__(message or f"HTTP {status_code} from {url}")

    def __str__(self) -> str:
        body = self.response_text.strip()
        if not body:
            detail = "empty body"
        elif body.startswith("<"):
            detail = f"HTML body ({len(body)} chars), see `.response_text`"
        else:
            snippet = " ".join(body[:_BODY_SNIPPET].split())
            detail = snippet if len(body) <= _BODY_SNIPPET else f"{snippet}..."
        return f"{super().__str__()} [{detail}]"


class WafBlockedError(TrenitHttpError):
    """Trenitalia's web application firewall refused the request.

    Raised on HTTP 403 and whenever a JSON endpoint answers with an HTML
    bot-challenge page. Slow down, rotate the proxy, or pass your own
    ``headers`` / ``impersonate``.
    """

    def __init__(
        self,
        status_code: int,
        url: str,
        response_text: str,
        message: str | None = None,
    ) -> None:
        super().__init__(
            status_code,
            url,
            response_text,
            message or f"Blocked by Trenitalia's WAF (HTTP {status_code} on {url})",
        )


class RateLimitError(TrenitHttpError):
    """Trenitalia throttled the request (HTTP 429).

    Attributes:
        retry_after: Seconds to wait before retrying, taken from the
            ``Retry-After`` header. ``None`` when the header is absent or
            cannot be parsed.
    """

    def __init__(
        self,
        status_code: int,
        url: str,
        response_text: str,
        retry_after: float | None = None,
    ) -> None:
        self.retry_after = retry_after
        hint = f", retry after {retry_after:g}s" if retry_after is not None else ""
        super().__init__(
            status_code, url, response_text, f"Rate limited by {url}{hint}"
        )

    @classmethod
    def from_headers(
        cls,
        status_code: int,
        url: str,
        response_text: str,
        headers: Mapping[str, str | None],
    ) -> Self:
        """Build the error, decoding the ``Retry-After`` header if present.

        Args:
            status_code: HTTP status code of the response.
            url: URL of the request.
            response_text: Body of the response.
            headers: Response headers. The lookup is case-insensitive, so
                both a ``curl_cffi`` ``Headers`` mapping and a plain ``dict``
                work.
        """
        return cls(
            status_code,
            url,
            response_text,
            _parse_retry_after(_header_value(headers, "retry-after")),
        )


def _header_value(headers: Mapping[str, str | None], name: str) -> str | None:
    """Read a header from any mapping, ignoring the case of its name."""
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return None


def _parse_retry_after(value: str | None) -> float | None:
    """Decode a ``Retry-After`` header to seconds.

    Accepts both forms allowed by RFC 9110: delay-seconds and an HTTP-date.

    Args:
        value: Raw header value, or ``None`` when absent.

    Returns:
        Delay in seconds, or ``None`` when the value is missing or malformed.
    """
    if not value:
        return None
    try:
        return max(float(value.strip()), 0.0)
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max((when - datetime.now(tz=when.tzinfo)).total_seconds(), 0.0)


class UpstreamSchemaError(TrenitError):
    """Trenitalia answered 200 OK with JSON that does not have the expected shape.

    Raised when a required key is missing, the top-level type is not the one
    pytrenit expects, the body is not JSON at all, or the API reports an
    application-level error object.

    Attributes:
        payload: The decoded JSON body when there is one, otherwise ``None``.
    """

    def __init__(self, message: str, *, payload: object = None) -> None:
        self.payload = payload
        super().__init__(message)
