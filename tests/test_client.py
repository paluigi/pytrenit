"""Tests for pytrenit.client. No network: fake sessions only.

Most tests run twice, once per client, to pin down that the synchronous and
asynchronous clients behave identically.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Iterator
from datetime import datetime
from typing import Any

import pytest
from curl_cffi.requests.exceptions import ConnectionError as CurlConnectionError
from curl_cffi.requests.exceptions import Timeout

import pytrenit
from conftest import (
    FakeAsyncSession,
    FakeResponse,
    FakeSession,
    SessionLog,
    load_fixture,
)
from pytrenit import AsyncTrenitClient, TrenitClient
from pytrenit.endpoints import (
    LOCATIONS_SEARCH_URL,
    SITE_URL,
    TICKET_SOLUTIONS_URL,
    build_solutions_payload,
)
from pytrenit.exceptions import (
    RateLimitError,
    TrenitConnectionError,
    TrenitError,
    TrenitHttpError,
    TrenitTimeoutError,
    UpstreamSchemaError,
    WafBlockedError,
)
from pytrenit.models import Station, TrainSolution

STATIONS_FIXTURE = load_fixture("locations_search.json")
SOLUTIONS_FIXTURE = load_fixture("ticket_solutions.json")
ERROR_FIXTURE = load_fixture("ticket_solutions_error.json")
JSON = {"content-type": "application/json"}
HTML = {"content-type": "text/html"}
DEPARTURE = datetime(2026, 11, 30, 8, 0)

Client = TrenitClient | AsyncTrenitClient
KINDS = ["sync", "async"]

# One wrong answer from the server, and the error it must become.
HTTP_ERRORS = [
    pytest.param(
        FakeResponse(403, "<html><body>Access Denied</body></html>", dict(HTML)),
        WafBlockedError,
        id="waf-403",
    ),
    pytest.param(
        FakeResponse(200, "<!doctype html><html>One moment...</html>", dict(HTML)),
        WafBlockedError,
        id="challenge-page-with-200",
    ),
    pytest.param(
        FakeResponse(200, "\n  <html><script>challenge()</script></html>"),
        WafBlockedError,
        id="html-without-content-type",
    ),
    pytest.param(
        FakeResponse(429, "", {"content-type": "text/plain", "Retry-After": "30"}),
        RateLimitError,
        id="rate-limit",
    ),
    pytest.param(
        FakeResponse(500, "boom", {"content-type": "text/plain"}),
        TrenitHttpError,
        id="server-error",
    ),
    pytest.param(
        FakeResponse(404, body=ERROR_FIXTURE, headers=dict(JSON)),
        TrenitHttpError,
        id="not-found",
    ),
    pytest.param(
        FakeResponse(200, "not json at all", {"content-type": "text/plain"}),
        UpstreamSchemaError,
        id="not-json",
    ),
    pytest.param(
        FakeResponse(200, body=ERROR_FIXTURE, headers=dict(JSON)),
        UpstreamSchemaError,
        id="error-object",
    ),
    pytest.param(
        FakeResponse(200, body={"unexpected": True}, headers=dict(JSON)),
        UpstreamSchemaError,
        id="unexpected-shape",
    ),
]
TRANSPORT_ERRORS = [
    pytest.param(Timeout("timed out", 28), TrenitTimeoutError, id="timeout"),
    pytest.param(
        CurlConnectionError("refused", 7), TrenitConnectionError, id="connection"
    ),
]

# Both entry points, and the arguments each needs.
SEARCHES = [
    ("search_stations", ("Roma",)),
    ("search_solutions", (830008409, 830001700, DEPARTURE)),
]


def make_client(kind: str, log: SessionLog, **options: Any) -> Client:
    """A client of the given kind whose transport uses the fake sessions."""
    log.session_type = FakeAsyncSession if kind == "async" else FakeSession
    client_class = AsyncTrenitClient if kind == "async" else TrenitClient
    client = client_class(**{"delay_range": None, "auto_warmup": False, **options})
    client._transport.session_factory = log.factory
    return client


async def call(client: Client, method: str, *args: Any, **kwargs: Any) -> Any:
    """Call a method on either client and return its result."""
    result = getattr(client, method)(*args, **kwargs)
    if isinstance(result, Awaitable):
        return await result
    return result


def client_class_for(kind: str) -> type[Client]:
    return AsyncTrenitClient if kind == "async" else TrenitClient


def stations_response() -> FakeResponse:
    return FakeResponse(body=STATIONS_FIXTURE, headers=dict(JSON))


def solutions_response() -> FakeResponse:
    return FakeResponse(body=SOLUTIONS_FIXTURE, headers=dict(JSON))


def homepage(status: int = 200) -> FakeResponse:
    return FakeResponse(
        status_code=status,
        body="<!doctype html><html><head><title>le Frecce</title></head></html>",
        headers=dict(HTML),
        url=SITE_URL,
    )


def urls(log: SessionLog) -> list[str]:
    return [request.url for request in log.sent]


@pytest.fixture
def log() -> Iterator[SessionLog]:
    yield SessionLog()


@pytest.mark.parametrize("kind", KINDS)
class TestStations:
    async def test_it_returns_the_captured_stations(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [stations_response()]
        stations: list[Station] = await call(
            make_client(kind, log), "search_stations", "Milano", 5
        )
        assert len(stations) == 10
        assert stations[1] == Station(
            id=830001700,
            name="Milano Centrale",
            display_name="Milano Centrale",
            multistation=False,
            raw=STATIONS_FIXTURE[1],
        )

    async def test_the_request(self, kind: str, log: SessionLog) -> None:
        log.script = [stations_response()]
        await call(make_client(kind, log), "search_stations", "Milano", 5)
        assert urls(log) == [LOCATIONS_SEARCH_URL]
        assert log.sent[0].method == "GET"
        assert log.sent[0].params == {"name": "Milano", "limit": "5"}

    @pytest.mark.parametrize("query", ["", "  "])
    async def test_a_blank_query_sends_nothing(
        self, kind: str, log: SessionLog, query: str
    ) -> None:
        client = make_client(kind, log)
        with pytest.raises(ValueError, match="query"):
            await call(client, "search_stations", query)
        assert log.sessions == []


@pytest.mark.parametrize("kind", KINDS)
class TestSolutions:
    async def test_it_returns_the_captured_solutions(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [solutions_response()]
        solutions: list[TrainSolution] = await call(
            make_client(kind, log), "search_solutions", 830008409, 830001700, DEPARTURE
        )
        assert len(solutions) == 10
        assert solutions[0].train_number == "9516"
        assert solutions[0].min_price_eur == 85.9
        assert len(solutions[0].offers) == 12

    async def test_the_request(self, kind: str, log: SessionLog) -> None:
        log.script = [solutions_response()]
        await call(
            make_client(kind, log), "search_solutions", 830008409, 830001700, DEPARTURE
        )
        assert urls(log) == [TICKET_SOLUTIONS_URL]
        assert log.sent[0].method == "POST"
        assert log.sent[0].json == build_solutions_payload(
            origin_id=830008409, destination_id=830001700, departure_time=DEPARTURE
        )

    async def test_the_filters_and_paging_reach_the_request(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [solutions_response()]
        await call(
            make_client(kind, log),
            "search_solutions",
            830008409,
            830001700,
            DEPARTURE,
            adults=2,
            children=1,
            frecce_only=True,
            regional_only=True,
            direct_only=True,
            limit=5,
            offset=10,
        )
        body = log.sent[0].json
        assert body["adults"] == 2
        assert body["children"] == 1
        assert body["criteria"] == {
            "frecceOnly": True,
            "regionalOnly": True,
            "noChanges": True,
            "order": "DEPARTURE_DATE",
            "limit": 5,
            "offset": 10,
            "intercityOnly": False,
            "tourismOnly": False,
        }

    async def test_the_wrapper_identifiers_are_kept(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [solutions_response()]
        client = make_client(kind, log)
        assert client.last_search_id is None
        await call(client, "search_solutions", 830008409, 830001700, DEPARTURE)
        assert client.last_search_id == SOLUTIONS_FIXTURE["searchId"]
        assert client.last_cart_id == SOLUTIONS_FIXTURE["cartId"]

    @pytest.mark.parametrize("kwargs", [{"limit": 11}, {"adults": 0}, {"offset": -1}])
    async def test_invalid_arguments_send_nothing(
        self, kind: str, log: SessionLog, kwargs: dict[str, int]
    ) -> None:
        client = make_client(kind, log)
        with pytest.raises(ValueError):
            await call(
                client, "search_solutions", 830008409, 830001700, DEPARTURE, **kwargs
            )
        assert log.sessions == []


@pytest.mark.parametrize("kind", KINDS)
class TestWarmup:
    async def test_the_first_search_warms_up_once(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [homepage(), stations_response(), stations_response()]
        client = make_client(kind, log, auto_warmup=True)
        for _ in range(2):
            await call(client, "search_stations", "Roma")
        assert urls(log) == [SITE_URL, LOCATIONS_SEARCH_URL, LOCATIONS_SEARCH_URL]

    async def test_nothing_is_sent_before_the_first_search(
        self, kind: str, log: SessionLog
    ) -> None:
        make_client(kind, log, auto_warmup=True)
        assert log.sessions == []

    async def test_the_home_page_is_requested_like_a_page_view(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [homepage(), stations_response()]
        client = make_client(kind, log, auto_warmup=True)
        await call(client, "search_stations", "Roma")
        warmup, search = log.sent
        assert warmup.method == "GET"
        assert warmup.headers is not None
        assert warmup.headers["Accept"].startswith("text/html,")
        assert warmup.headers["Origin"] is None
        assert warmup.headers["Sec-Fetch-Mode"] == "navigate"
        assert warmup.headers["Sec-Fetch-Dest"] == "document"
        assert search.headers is None

    async def test_a_refused_home_page_does_not_stop_the_search(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [homepage(403), stations_response()]
        client = make_client(kind, log, auto_warmup=True)
        assert len(await call(client, "search_stations", "Roma")) == 10

    async def test_a_failed_warmup_is_retried_by_the_next_search(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [Timeout("timed out", 28), homepage(), stations_response()]
        client = make_client(kind, log, auto_warmup=True)
        with pytest.raises(TrenitTimeoutError):
            await call(client, "search_stations", "Roma")
        assert len(await call(client, "search_stations", "Roma")) == 10
        assert urls(log) == [SITE_URL, SITE_URL, LOCATIONS_SEARCH_URL]

    async def test_auto_warmup_can_be_turned_off(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [stations_response()]
        client = make_client(kind, log, auto_warmup=False)
        await call(client, "search_stations", "Roma")
        assert urls(log) == [LOCATIONS_SEARCH_URL]

    @pytest.mark.parametrize(
        ("status", "expected"), [(200, True), (302, True), (403, False), (500, False)]
    )
    async def test_an_explicit_warmup_reports_success(
        self, kind: str, log: SessionLog, status: int, expected: bool
    ) -> None:
        log.script = [homepage(status), stations_response()]
        client = make_client(kind, log, auto_warmup=True)
        assert await call(client, "warmup") is expected
        await call(client, "search_stations", "Roma")
        assert urls(log) == [SITE_URL, LOCATIONS_SEARCH_URL]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("method", "args"), SEARCHES)
class TestErrors:
    @pytest.mark.parametrize(("response", "expected"), HTTP_ERRORS)
    async def test_a_bad_answer_becomes_the_right_error(
        self,
        kind: str,
        method: str,
        args: tuple[Any, ...],
        response: FakeResponse,
        expected: type[Exception],
    ) -> None:
        log = SessionLog()
        log.script = [response]
        client = make_client(kind, log)
        with pytest.raises(expected) as info:
            await call(client, method, *args)
        assert type(info.value) is expected
        if isinstance(info.value, TrenitHttpError):
            assert info.value.status_code == response.status_code
            assert info.value.url == response.url
            assert info.value.response_text == response.text
        else:
            # A 200 OK whose body cannot be used keeps that body as evidence.
            assert response.status_code == 200
            try:
                body: object = response.json()
            except ValueError:
                body = None
            assert info.value.payload == body

    @pytest.mark.parametrize(("error", "expected"), TRANSPORT_ERRORS)
    async def test_a_transport_failure_keeps_its_cause(
        self,
        kind: str,
        method: str,
        args: tuple[Any, ...],
        error: Exception,
        expected: type[Exception],
    ) -> None:
        log = SessionLog()
        log.script = [error]
        client = make_client(kind, log)
        with pytest.raises(expected) as info:
            await call(client, method, *args)
        assert isinstance(info.value, TrenitConnectionError)
        assert isinstance(info.value, TrenitError)
        assert info.value.__cause__ is error
        assert info.value.url == log.sent[0].url

    async def test_the_rate_limit_error_says_how_long_to_wait(
        self, kind: str, method: str, args: tuple[Any, ...]
    ) -> None:
        log = SessionLog()
        log.script = [FakeResponse(429, "", {"Retry-After": "30"})]
        client = make_client(kind, log)
        with pytest.raises(RateLimitError) as info:
            await call(client, method, *args)
        assert info.value.retry_after == 30.0


@pytest.mark.parametrize("kind", KINDS)
class TestLifecycle:
    async def test_the_context_manager_closes_the_session(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [stations_response()]
        client = make_client(kind, log)
        if kind == "async":
            async with client:
                await client.search_stations("Roma")
        else:
            with client:
                client.search_stations("Roma")
        assert log.sessions[0].closed

    async def test_close_without_a_context_manager(
        self, kind: str, log: SessionLog
    ) -> None:
        log.script = [stations_response()]
        client = make_client(kind, log)
        await call(client, "search_stations", "Roma")
        await call(client, "close")
        await call(client, "close")
        assert log.sessions[0].closed

    async def test_close_before_any_request(self, kind: str, log: SessionLog) -> None:
        await call(make_client(kind, log), "close")
        assert log.sessions == []

    def test_the_settings_reach_the_config(self, kind: str, log: SessionLog) -> None:
        proxy = "http://user:pass@proxy.example.com:8080"
        client = make_client(
            kind,
            log,
            proxy=proxy,
            timeout=4,
            headers={"User-Agent": "CustomAgent/1.0"},
        )
        assert client.config.proxies == {"http": proxy, "https": proxy}
        assert client.config.timeout == 4
        assert client.config.user_agent == "CustomAgent/1.0"

    def test_defaults(self, kind: str) -> None:
        client = client_class_for(kind)()
        assert client.config.delay_range == (0.10, 0.90)
        assert client.config.timeout == 15.0
        assert client.auto_warmup is True
        assert client.config.user_agent

    @pytest.mark.parametrize(
        "options",
        [
            {"proxy": ""},
            {"proxy": {"ftp": "http://a:1"}},
            {"delay_range": (0.9, 0.1)},
            {"timeout": 0},
        ],
    )
    def test_invalid_settings_fail_at_construction(
        self, kind: str, options: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError):
            client_class_for(kind)(**options)


class TestParity:
    @pytest.mark.parametrize(
        "member", ["__init__", "search_stations", "search_solutions", "warmup"]
    )
    def test_both_clients_take_the_same_arguments(self, member: str) -> None:
        sync = inspect.signature(getattr(TrenitClient, member))
        other = inspect.signature(getattr(AsyncTrenitClient, member))
        assert list(sync.parameters) == list(other.parameters)
        for name, sync_parameter in sync.parameters.items():
            other_parameter = other.parameters[name]
            assert sync_parameter.default == other_parameter.default
            assert sync_parameter.kind == other_parameter.kind

    async def test_both_clients_return_the_same_solutions(self) -> None:
        sync_log, other_log = SessionLog(), SessionLog()
        sync_log.script = [solutions_response()]
        other_log.script = [solutions_response()]
        sync = make_client("sync", sync_log).search_solutions(
            830008409, 830001700, DEPARTURE
        )
        other = await make_client("async", other_log).search_solutions(
            830008409, 830001700, DEPARTURE
        )
        assert [s.model_dump(exclude={"raw"}) for s in sync] == [
            s.model_dump(exclude={"raw"}) for s in other
        ]

    def test_the_package_exports_the_public_api(self) -> None:
        for name in pytrenit.__all__:
            assert hasattr(pytrenit, name)
        assert pytrenit.__version__ == "0.1.0"
