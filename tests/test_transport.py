"""Tests for pytrenit.transport. No network: fake sessions only."""

from __future__ import annotations

import asyncio
import logging
import random
from types import SimpleNamespace
from typing import Any

import pytest
from curl_cffi.requests.exceptions import ConnectionError as CurlConnectionError
from curl_cffi.requests.exceptions import ImpersonateError, ProxyError, Timeout

from conftest import TEST_URL, FakeResponse, SessionLog
from pytrenit import transport as transport_module
from pytrenit.exceptions import TrenitConnectionError, TrenitTimeoutError
from pytrenit.transport import (
    DEFAULT_HEADERS,
    DEFAULT_TIMEOUT,
    AsyncTransport,
    SyncTransport,
    TransportConfig,
    client_hints_for,
    impersonate_profile_for,
    normalize_proxy,
)

CHROME_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like"
    " Gecko) Chrome/130.0.0.0 Safari/537.36"
)
EDGE_WIN = CHROME_WIN + " Edg/130.0.0.0"
CHROME_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML,"
    " like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
CHROME_LINUX = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/130.0.0.0 Safari/537.36"
)
CHROME_ANDROID = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/130.0.0.0 Mobile Safari/537.36"
)
ANDROID_TABLET = (
    "Mozilla/5.0 (Linux; Android 9; SM-T590) AppleWebKit/537.36 (KHTML, like"
    " Gecko) Chrome/130.0.0.0 Safari/537.36"
)
CHROME_IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15"
    " (KHTML, like Gecko) CriOS/130.0.0.0 Mobile/15E148 Safari/604.1"
)
SAFARI_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"
    " (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
)
FIREFOX_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
)
OPERA_WIN = CHROME_WIN + " OPR/115.0.0.0"
BROWSER_ORDER = [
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
]


def a_sync_transport(log: SessionLog, **config: Any) -> SyncTransport:
    transport = SyncTransport(TransportConfig(**{"delay_range": None, **config}))
    transport.session_factory = log.factory
    return transport


def an_async_transport(log: SessionLog, **config: Any) -> AsyncTransport:
    transport = AsyncTransport(TransportConfig(**{"delay_range": None, **config}))
    transport.session_factory = log.factory
    return transport


@pytest.fixture
def sync_clock(
    monkeypatch: pytest.MonkeyPatch, sync_log: SessionLog
) -> list[tuple[float, int]]:
    """Record ``(delay, requests already sent)`` for every synchronous sleep."""
    sleeps: list[tuple[float, int]] = []

    def sleep(delay: float) -> None:
        sleeps.append((delay, len(sync_log.sent)))

    monkeypatch.setattr(transport_module, "time", SimpleNamespace(sleep=sleep))
    return sleeps


@pytest.fixture
def async_clock(
    monkeypatch: pytest.MonkeyPatch, async_log: SessionLog
) -> list[tuple[float, int]]:
    """Record ``(delay, requests already sent)`` for every asynchronous sleep."""
    sleeps: list[tuple[float, int]] = []

    async def sleep(delay: float) -> None:
        sleeps.append((delay, len(async_log.sent)))

    monkeypatch.setattr(
        transport_module,
        "asyncio",
        SimpleNamespace(sleep=sleep, get_running_loop=asyncio.get_running_loop),
    )
    return sleeps


def family_of(user_agent: str) -> str:
    if "Edg/" in user_agent:
        return "Edge"
    if "Safari/" in user_agent and "Chrome/" not in user_agent:
        return "Safari"
    return "Chrome"


class TestUserAgentOverride:
    @pytest.mark.parametrize(
        "name", ["User-Agent", "user-agent", "USER-AGENT", "uSeR-aGeNt"]
    )
    def test_a_supplied_user_agent_is_sent_verbatim(self, name: str) -> None:
        config = TransportConfig(headers={name: "CustomAgent/1.0"}, delay_range=None)
        assert config.user_agent == "CustomAgent/1.0"
        assert config.headers["User-Agent"] == "CustomAgent/1.0"

    def test_a_supplied_user_agent_wins_over_sampling(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            transport_module, "_sample_user_agent", lambda rng: "Sampled/9.9"
        )
        config = TransportConfig(headers={"User-Agent": CHROME_WIN}, delay_range=None)
        assert config.user_agent == CHROME_WIN
        assert "Sampled/9.9" not in config.headers.values()

    def test_the_last_spelling_of_a_repeated_header_wins(self) -> None:
        config = TransportConfig(
            headers={"user-agent": "First/1.0", "User-Agent": "Second/2.0"},
            delay_range=None,
        )
        assert config.user_agent == "Second/2.0"

    def test_other_custom_headers_are_kept(self) -> None:
        config = TransportConfig(
            headers={"User-Agent": CHROME_WIN, "X-Api-Key": "secret"},
            delay_range=None,
        )
        assert config.headers["X-Api-Key"] == "secret"

    def test_custom_headers_override_defaults_case_insensitively(self) -> None:
        config = TransportConfig(
            headers={
                "User-Agent": CHROME_WIN,
                "ACCEPT": "text/plain",
                "referer": "https://example.org/",
            },
            delay_range=None,
        )
        assert config.headers["Accept"] == "text/plain"
        assert config.headers["Referer"] == "https://example.org/"
        assert config.headers["Origin"] == DEFAULT_HEADERS["Origin"]

    def test_none_removes_a_default_header(self) -> None:
        config = TransportConfig(
            headers={"User-Agent": CHROME_WIN, "Sec-Fetch-Site": None},
            delay_range=None,
        )
        assert "Sec-Fetch-Site" not in config.headers
        assert "Accept" in config.headers

    def test_a_callers_own_client_hints_win(self) -> None:
        config = TransportConfig(
            headers={"User-Agent": CHROME_WIN, "sec-ch-ua": '"Chromium";v="1"'},
            delay_range=None,
        )
        assert config.headers["sec-ch-ua"] == '"Chromium";v="1"'
        assert config.headers["sec-ch-ua-platform"] == '"Windows"'

    def test_removing_the_user_agent_header_sends_none(self) -> None:
        config = TransportConfig(headers={"User-Agent": None}, delay_range=None)
        assert config.user_agent is None
        assert "User-Agent" not in config.headers
        assert "sec-ch-ua" not in config.headers
        assert config.impersonate == "chrome"


class TestUserAgentSampling:
    def test_a_user_agent_is_sampled_when_none_is_supplied(self) -> None:
        config = TransportConfig(delay_range=None)
        assert config.user_agent
        assert config.user_agent.startswith("Mozilla/5.0")

    def test_sampled_user_agents_are_desktop_browsers(self) -> None:
        agents = {
            TransportConfig(delay_range=None, rng=random.Random(i)).user_agent
            for i in range(60)
        }
        assert None not in agents
        assert len(agents) > 1, "every client got the same User-Agent"
        for agent in agents:
            assert agent is not None
            assert not any(
                token in agent for token in ("Mobile", "Android", "iPhone", "iPad")
            )

    def test_chrome_edge_and_safari_are_all_sampled(self) -> None:
        agents = {
            TransportConfig(delay_range=None, rng=random.Random(i)).user_agent or ""
            for i in range(300)
        }
        assert {family_of(agent) for agent in agents} == {"Chrome", "Edge", "Safari"}

    def test_the_tls_profile_follows_the_sampled_user_agent(self) -> None:
        for i in range(50):
            config = TransportConfig(delay_range=None, rng=random.Random(i))
            assert config.impersonate in {"chrome", "safari"}
            assert config.impersonate == impersonate_profile_for(
                config.user_agent or ""
            )

    def test_client_hints_match_the_sampled_user_agent(self) -> None:
        for i in range(80):
            config = TransportConfig(delay_range=None, rng=random.Random(i))
            agent = config.user_agent or ""
            if "Chrome/" in agent:
                major = agent.split("Chrome/")[1].split(".")[0]
                assert f'v="{major}"' in config.headers["sec-ch-ua"]
            else:
                assert "sec-ch-ua" not in config.headers

    @pytest.mark.parametrize(
        ("profile", "user_agent"),
        [
            ("safari", CHROME_WIN),
            ("firefox136", SAFARI_MAC),
            ("chrome", SAFARI_MAC),
        ],
    )
    def test_an_explicit_impersonate_profile_wins(
        self, profile: str, user_agent: str
    ) -> None:
        config = TransportConfig(
            headers={"User-Agent": user_agent}, impersonate=profile, delay_range=None
        )
        assert config.impersonate == profile

    def test_the_built_in_list_is_used_when_the_catalogue_is_broken(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        transport_module._warn_catalogue_unavailable.cache_clear()
        monkeypatch.setattr(transport_module, "_user_agent_catalogue", lambda: None)
        with caplog.at_level(logging.WARNING, logger="pytrenit.transport"):
            agents = {
                TransportConfig(delay_range=None, rng=random.Random(i)).user_agent
                for i in range(20)
            }
        assert agents == set(transport_module._FALLBACK_USER_AGENTS)
        assert "fake-useragent catalogue could not be loaded" in caplog.text


class TestImpersonateProfile:
    @pytest.mark.parametrize(
        ("user_agent", "profile"),
        [
            (CHROME_WIN, "chrome"),
            (CHROME_MAC, "chrome"),
            (CHROME_LINUX, "chrome"),
            (EDGE_WIN, "chrome"),
            (OPERA_WIN, "chrome"),
            (SAFARI_MAC, "safari"),
            (FIREFOX_WIN, "firefox"),
            (CHROME_ANDROID, "chrome_android"),
            (CHROME_IPHONE, "safari_ios"),
            ("CustomAgent/1.0", "chrome"),
            ("", "chrome"),
        ],
    )
    def test_profile_matches_the_browser_family(
        self, user_agent: str, profile: str
    ) -> None:
        assert impersonate_profile_for(user_agent) == profile


class TestClientHints:
    def test_chrome_on_windows(self) -> None:
        assert client_hints_for(CHROME_WIN) == {
            "sec-ch-ua": (
                '"Google Chrome";v="130", "Chromium";v="130", "Not?A_Brand";v="99"'
            ),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
        }

    def test_edge_lists_the_edge_brand(self) -> None:
        assert client_hints_for(EDGE_WIN) == {
            "sec-ch-ua": (
                '"Chromium";v="130", "Microsoft Edge";v="130", "Not?A_Brand";v="99"'
            ),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
        }

    @pytest.mark.parametrize(
        ("user_agent", "platform"),
        [
            (CHROME_MAC, "macOS"),
            (CHROME_LINUX, "Linux"),
            (CHROME_ANDROID, "Android"),
            (CHROME_IPHONE, "iOS"),
        ],
    )
    def test_platform_is_read_from_the_user_agent(
        self, user_agent: str, platform: str
    ) -> None:
        assert client_hints_for(user_agent)["sec-ch-ua-platform"] == f'"{platform}"'

    @pytest.mark.parametrize(
        ("user_agent", "mobile"),
        [(CHROME_ANDROID, "?1"), (CHROME_IPHONE, "?1"), (ANDROID_TABLET, "?0")],
    )
    def test_mobile_flag(self, user_agent: str, mobile: str) -> None:
        assert client_hints_for(user_agent)["sec-ch-ua-mobile"] == mobile

    @pytest.mark.parametrize(
        "user_agent", [SAFARI_MAC, FIREFOX_WIN, "CustomAgent/1.0", "Chrome/", ""]
    )
    def test_no_hints_without_a_chromium_version(self, user_agent: str) -> None:
        assert client_hints_for(user_agent) == {}

    def test_hints_reach_the_merged_headers(self) -> None:
        config = TransportConfig(headers={"User-Agent": EDGE_WIN}, delay_range=None)
        assert config.headers["sec-ch-ua"].startswith(
            '"Chromium";v="130", "Microsoft Edge"'
        )


class TestHeaderOrder:
    def test_default_headers_match_the_website_request(self) -> None:
        assert dict(DEFAULT_HEADERS) == {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
            "Origin": "https://www.lefrecce.it",
            "Referer": "https://www.lefrecce.it/",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        }

    def test_known_headers_come_in_browser_order(self) -> None:
        config = TransportConfig(headers={"User-Agent": CHROME_WIN}, delay_range=None)
        assert list(config.headers) == BROWSER_ORDER

    def test_safari_headers_skip_the_client_hints(self) -> None:
        config = TransportConfig(headers={"User-Agent": SAFARI_MAC}, delay_range=None)
        assert list(config.headers) == BROWSER_ORDER[3:]

    def test_unknown_headers_go_last_and_keep_their_spelling(self) -> None:
        config = TransportConfig(
            headers={"User-Agent": CHROME_WIN, "sec-gpc": "1", "X-Custom": "yes"},
            delay_range=None,
        )
        assert list(config.headers) == [*BROWSER_ORDER, "sec-gpc", "X-Custom"]

    def test_known_names_are_respelled_as_browsers_spell_them(self) -> None:
        config = TransportConfig(
            headers={"user-agent": CHROME_WIN, "accept-language": "de-DE,de;q=0.9"},
            delay_range=None,
        )
        assert list(config.headers) == BROWSER_ORDER
        assert config.headers["Accept-Language"] == "de-DE,de;q=0.9"


class TestJitter:
    def test_none_disables_delays(self) -> None:
        assert TransportConfig(delay_range=None).draw_delay() == 0.0

    def test_default_range_is_a_tenth_to_nine_tenths_of_a_second(self) -> None:
        config = TransportConfig(rng=random.Random(0))
        assert config.delay_range == (0.10, 0.90)

    def test_delays_stay_in_range_on_a_hundredth_of_a_second(self) -> None:
        config = TransportConfig(delay_range=(0.10, 0.90), rng=random.Random(0))
        draws = [config.draw_delay() for _ in range(2000)]
        assert all(0.10 <= draw <= 0.90 for draw in draws)
        assert all(round(draw, 2) == draw for draw in draws)
        assert len(set(draws)) > 50

    def test_delays_never_exceed_the_upper_bound_off_the_grid(self) -> None:
        config = TransportConfig(delay_range=(0.0, 0.005), rng=random.Random(0))
        assert all(config.draw_delay() <= 0.005 for _ in range(500))

    def test_an_equal_pair_gives_a_fixed_delay(self) -> None:
        config = TransportConfig(delay_range=(0.25, 0.25), rng=random.Random(0))
        assert {config.draw_delay() for _ in range(100)} == {0.25}

    def test_a_seeded_rng_makes_delays_reproducible(self) -> None:
        draws = [
            [TransportConfig(rng=random.Random(42)).draw_delay() for _ in range(20)]
            for _ in range(2)
        ]
        assert draws[0] == draws[1]

    @pytest.mark.parametrize(
        "delay_range",
        [
            (-0.1, 0.5),
            (0.9, 0.1),
            (0.0, float("inf")),
            (float("nan"), 1.0),
            (1.0,),
            (1.0, 2.0, 3.0),
            5,
        ],
    )
    def test_invalid_ranges_are_rejected(self, delay_range: Any) -> None:
        with pytest.raises(ValueError, match="delay_range"):
            TransportConfig(delay_range=delay_range)

    def test_sync_transport_sleeps_before_each_request(
        self, sync_log: SessionLog, sync_clock: list[tuple[float, int]]
    ) -> None:
        sync_log.script = [FakeResponse(body={}), FakeResponse(body={})]
        transport = a_sync_transport(sync_log, delay_range=(0.25, 0.25))
        transport.request("GET", TEST_URL)
        transport.request("GET", TEST_URL)
        assert sync_clock == [(0.25, 0), (0.25, 1)]

    async def test_async_transport_sleeps_before_each_request(
        self, async_log: SessionLog, async_clock: list[tuple[float, int]]
    ) -> None:
        async_log.script = [FakeResponse(body={}), FakeResponse(body={})]
        transport = an_async_transport(async_log, delay_range=(0.25, 0.25))
        await transport.request("GET", TEST_URL)
        await transport.request("GET", TEST_URL)
        assert async_clock == [(0.25, 0), (0.25, 1)]

    def test_no_sleep_happens_when_disabled(
        self, sync_log: SessionLog, sync_clock: list[Any]
    ) -> None:
        sync_log.script = [FakeResponse(body={})]
        a_sync_transport(sync_log).request("GET", TEST_URL)
        assert sync_clock == []


class TestProxy:
    @pytest.mark.parametrize(
        "url",
        [
            "http://user:pass@proxy.example.com:8080",
            "https://proxy.example.com:3128",
            "socks5://user:pass@proxy.example.com:1080",
            "socks5h://proxy.example.com:1080",
        ],
    )
    def test_a_url_applies_to_http_and_https(self, url: str) -> None:
        assert normalize_proxy(url) == {"http": url, "https": url}

    def test_a_mapping_is_normalised(self) -> None:
        assert normalize_proxy({"HTTPS": "http://a:1", "http": "http://b:2"}) == {
            "https": "http://a:1",
            "http": "http://b:2",
        }
        assert normalize_proxy({"all": "socks5://c:3"}) == {"all": "socks5://c:3"}

    @pytest.mark.parametrize("proxy", [None, {}])
    def test_no_proxy(self, proxy: Any) -> None:
        assert normalize_proxy(proxy) is None

    @pytest.mark.parametrize(
        "proxy", ["", "   ", {"ftp": "http://a:1"}, {"nope": "x", "HTTPS": "y"}]
    )
    def test_invalid_proxies_are_rejected(self, proxy: Any) -> None:
        with pytest.raises(ValueError, match="proxy"):
            TransportConfig(proxy=proxy, delay_range=None)

    def test_proxy_reaches_the_sync_session(self, sync_log: SessionLog) -> None:
        sync_log.script = [FakeResponse(body={})]
        a_sync_transport(sync_log, proxy="socks5://h:1080").request("GET", TEST_URL)
        assert sync_log.kwargs["proxies"] == {
            "http": "socks5://h:1080",
            "https": "socks5://h:1080",
        }

    def test_a_dict_proxy_reaches_the_config(self) -> None:
        config = TransportConfig(proxy={"https": "http://a:1"}, delay_range=None)
        assert config.proxies == {"https": "http://a:1"}


class TestTimeout:
    def test_default_timeout(self) -> None:
        assert TransportConfig(delay_range=None).timeout == DEFAULT_TIMEOUT == 15.0

    @pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
    def test_invalid_timeouts_are_rejected(self, timeout: float) -> None:
        with pytest.raises(ValueError, match="timeout"):
            TransportConfig(timeout=timeout, delay_range=None)


class TestSessionSetup:
    def test_the_session_is_created_lazily_and_reused(
        self, sync_log: SessionLog
    ) -> None:
        sync_log.script = [FakeResponse(body={}), FakeResponse(body={})]
        transport = a_sync_transport(sync_log)
        assert sync_log.sessions == []
        transport.request("GET", TEST_URL)
        transport.request("GET", TEST_URL)
        assert len(sync_log.sessions) == 1

    def test_the_session_gets_the_resolved_settings(self, sync_log: SessionLog) -> None:
        sync_log.script = [FakeResponse(body={})]
        a_sync_transport(
            sync_log, headers={"User-Agent": SAFARI_MAC}, proxy="http://a:1", timeout=4
        ).request("GET", TEST_URL)
        kwargs = sync_log.kwargs
        assert kwargs["impersonate"] == "safari"
        assert kwargs["proxies"] == {"http": "http://a:1", "https": "http://a:1"}
        assert kwargs["timeout"] == 4
        assert kwargs["headers"]["User-Agent"] == SAFARI_MAC
        # curl_cffi's own defaults would describe another browser build.
        assert kwargs["default_headers"] is False

    async def test_the_async_session_gets_the_resolved_settings(
        self, async_log: SessionLog
    ) -> None:
        async_log.script = [FakeResponse(body={})]
        await an_async_transport(async_log, headers={"User-Agent": EDGE_WIN}).request(
            "GET", TEST_URL
        )
        assert async_log.kwargs["impersonate"] == "chrome"
        assert async_log.kwargs["default_headers"] is False


class TestRequests:
    def test_the_sync_transport_forwards_the_request(
        self, sync_log: SessionLog
    ) -> None:
        sync_log.script = [FakeResponse(body={"ok": True})]
        response = a_sync_transport(sync_log).request(
            "POST", TEST_URL, params={"a": "1"}, json={"b": 2}
        )
        assert response.json() == {"ok": True}
        assert sync_log.sent[0].method == "POST"
        assert sync_log.sent[0].url == TEST_URL
        assert sync_log.sent[0].params == {"a": "1"}
        assert sync_log.sent[0].json == {"b": 2}

    async def test_the_async_transport_forwards_the_request(
        self, async_log: SessionLog
    ) -> None:
        async_log.script = [FakeResponse(body={"ok": True})]
        response = await an_async_transport(async_log).request(
            "POST", TEST_URL, params={"a": "1"}, json={"b": 2}
        )
        assert response.json() == {"ok": True}
        assert async_log.sent[0].params == {"a": "1"}
        assert async_log.sent[0].json == {"b": 2}

    def test_per_request_headers_are_forwarded(self, sync_log: SessionLog) -> None:
        sync_log.script = [FakeResponse(body={})]
        a_sync_transport(sync_log).request(
            "GET", TEST_URL, headers={"Accept": None, "Sec-Fetch-Mode": "navigate"}
        )
        assert sync_log.sent[0].headers == {
            "Accept": None,
            "Sec-Fetch-Mode": "navigate",
        }

    async def test_no_per_request_headers_by_default(
        self, async_log: SessionLog
    ) -> None:
        async_log.script = [FakeResponse(body={})]
        await an_async_transport(async_log).request("GET", TEST_URL)
        assert async_log.sent[0].headers is None
        assert async_log.sent[0].params is None
        assert async_log.sent[0].json is None


CURL_ERRORS = [
    pytest.param(
        Timeout("Operation timed out after 15001 milliseconds", 28),
        TrenitTimeoutError,
        "timed out after 15s",
        id="timeout",
    ),
    pytest.param(
        CurlConnectionError("Failed to connect to www.lefrecce.it port 443", 7),
        TrenitConnectionError,
        "Failed to connect",
        id="connection",
    ),
    pytest.param(
        ProxyError("Could not resolve proxy name", 5),
        TrenitConnectionError,
        "Could not resolve proxy name",
        id="proxy",
    ),
]


class TestErrorWrapping:
    @pytest.mark.parametrize(("curl_error", "expected", "message"), CURL_ERRORS)
    def test_sync_transport_errors(
        self,
        sync_log: SessionLog,
        curl_error: Exception,
        expected: type[Exception],
        message: str,
    ) -> None:
        sync_log.script = [curl_error]
        with pytest.raises(expected) as info:
            a_sync_transport(sync_log).request("GET", TEST_URL)
        assert info.value.__cause__ is curl_error
        assert info.value.url == TEST_URL
        assert message in str(info.value)

    @pytest.mark.parametrize(("curl_error", "expected", "message"), CURL_ERRORS)
    async def test_async_transport_errors(
        self,
        async_log: SessionLog,
        curl_error: Exception,
        expected: type[Exception],
        message: str,
    ) -> None:
        async_log.script = [curl_error]
        with pytest.raises(expected) as info:
            await an_async_transport(async_log).request("GET", TEST_URL)
        assert info.value.__cause__ is curl_error
        assert info.value.url == TEST_URL
        assert message in str(info.value)

    def test_an_unknown_impersonate_profile_is_a_value_error(
        self, sync_log: SessionLog
    ) -> None:
        sync_log.script = [ImpersonateError("Impersonating netscape is not supported")]
        with pytest.raises(ValueError, match="not supported"):
            a_sync_transport(sync_log, impersonate="netscape").request("GET", TEST_URL)

    async def test_an_unknown_impersonate_profile_is_a_value_error_async(
        self, async_log: SessionLog
    ) -> None:
        async_log.script = [ImpersonateError("Impersonating netscape is not supported")]
        with pytest.raises(ValueError, match="not supported"):
            await an_async_transport(async_log, impersonate="netscape").request(
                "GET", TEST_URL
            )

    async def test_a_timeout_is_also_a_connection_error(
        self, async_log: SessionLog
    ) -> None:
        async_log.script = [Timeout("timed out", 28)]
        with pytest.raises(TrenitConnectionError):
            await an_async_transport(async_log).request("GET", TEST_URL)


class TestLifecycle:
    def test_close_closes_the_sync_session(self, sync_log: SessionLog) -> None:
        sync_log.script = [FakeResponse(body={})]
        transport = a_sync_transport(sync_log)
        transport.close()
        transport.request("GET", TEST_URL)
        transport.close()
        transport.close()
        assert sync_log.sessions[0].closed

    def test_the_sync_context_manager_closes_the_session(
        self, sync_log: SessionLog
    ) -> None:
        sync_log.script = [FakeResponse(body={})]
        with a_sync_transport(sync_log) as transport:
            transport.request("GET", TEST_URL)
        assert sync_log.sessions[0].closed

    async def test_the_async_context_manager_closes_the_session(
        self, async_log: SessionLog
    ) -> None:
        async_log.script = [FakeResponse(body={})]
        async with an_async_transport(async_log) as transport:
            await transport.request("GET", TEST_URL)
        assert async_log.sessions[0].closed

    def test_the_session_is_rebuilt_for_a_new_event_loop(
        self, async_log: SessionLog
    ) -> None:
        async_log.script = [FakeResponse(body={"n": 1}), FakeResponse(body={"n": 2})]
        transport = an_async_transport(async_log)
        first = asyncio.run(transport.request("GET", TEST_URL))
        second = asyncio.run(transport.request("GET", TEST_URL))
        assert first.json() == {"n": 1}
        assert second.json() == {"n": 2}
        assert len(async_log.sessions) == 2

    def test_a_session_from_another_loop_is_dropped_not_closed(
        self, async_log: SessionLog
    ) -> None:
        async_log.script = [FakeResponse(body={})]
        transport = an_async_transport(async_log)
        asyncio.run(transport.request("GET", TEST_URL))
        asyncio.run(transport.close())
        assert async_log.sessions[0].closed is False
