"""Shared test doubles.

Nothing in this file talks to the network: the transports are pointed at fake
sessions that replay scripted responses and record what was sent.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from curl_cffi.requests.headers import Headers

FIXTURE_DIR = Path(__file__).parent / "fixtures"
TEST_URL = "https://www.lefrecce.it/Channels.Website.BFF.WEB/website/test"


def load_fixture(name: str) -> Any:
    """Parse a JSON file from ``tests/fixtures``."""
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


class FakeResponse:
    """Stands in for ``curl_cffi.requests.Response``.

    Args:
        status_code: HTTP status code of the response.
        body: Response body, as bytes, text, or a JSON-serializable value.
        headers: Response headers.
        url: URL the response was fetched from.
    """

    def __init__(
        self,
        status_code: int = 200,
        body: bytes | str | Any = b"",
        headers: dict[str, str] | None = None,
        url: str = TEST_URL,
    ) -> None:
        self.status_code = status_code
        if isinstance(body, bytes):
            self.content = body
        elif isinstance(body, str):
            self.content = body.encode("utf-8")
        else:
            self.content = json.dumps(body).encode("utf-8")
        # The real Headers class, so tests see the lookups production code sees.
        self.headers = Headers(headers or {})
        self.url = url

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content)


@dataclass
class SentRequest:
    """One request a fake session received."""

    method: str
    url: str
    params: dict[str, str] | None
    json: Any
    headers: dict[str, str | None] | None = None


class FakeSession:
    """Stands in for ``curl_cffi.requests.Session``.

    Every call to ``request`` records what was sent, then returns the next
    scripted response or raises the next scripted exception.
    """

    def __init__(
        self, script: list[FakeResponse | Exception], kwargs: dict[str, Any]
    ) -> None:
        self.kwargs = kwargs
        self.sent: list[SentRequest] = []
        self.closed = False
        self._script = script

    def _respond(self, method: str, url: str, kwargs: dict[str, Any]) -> FakeResponse:
        self.sent.append(
            SentRequest(
                method,
                url,
                kwargs.get("params"),
                kwargs.get("json"),
                kwargs.get("headers"),
            )
        )
        if not self._script:
            raise AssertionError("FakeSession ran out of scripted responses")
        item = self._script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        return self._respond(method, url, kwargs)

    def close(self) -> None:
        self.closed = True


class FakeAsyncSession(FakeSession):
    """Stands in for ``curl_cffi.requests.AsyncSession``."""

    async def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        return self._respond(method, url, kwargs)

    async def close(self) -> None:
        self.closed = True


@dataclass
class SessionLog:
    """Everything the fake sessions of one test were asked to do.

    Attributes:
        script: Responses and exceptions the sessions replay, in order.
        sessions: Every session the transport created.
        session_type: Which fake to instantiate.
    """

    script: list[FakeResponse | Exception] = field(default_factory=list)
    sessions: list[FakeSession] = field(default_factory=list)
    session_type: type[FakeSession] = FakeSession

    def factory(self, **kwargs: Any) -> FakeSession:
        """Drop-in for a transport's ``session_factory``.

        Sessions share one script, so a transport that rebuilds its session
        does not replay responses the previous one already returned.
        """
        session = self.session_type(self.script, kwargs)
        self.sessions.append(session)
        return session

    @property
    def sent(self) -> list[SentRequest]:
        """Every request received, across sessions."""
        return [request for session in self.sessions for request in session.sent]

    @property
    def kwargs(self) -> dict[str, Any]:
        """Keyword arguments the most recent session was created with."""
        return self.sessions[-1].kwargs


@pytest.fixture
def sync_log() -> Iterator[SessionLog]:
    yield SessionLog()


@pytest.fixture
def async_log() -> Iterator[SessionLog]:
    yield SessionLog(session_type=FakeAsyncSession)
