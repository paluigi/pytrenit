from __future__ import annotations

import email.utils
from datetime import UTC, datetime, timedelta

import pytest

from pytrenit import exceptions as ex
from pytrenit.exceptions import _parse_retry_after


class TestHierarchy:
    @pytest.mark.parametrize(
        "cls",
        [
            ex.TrenitConnectionError,
            ex.TrenitTimeoutError,
            ex.TrenitHttpError,
            ex.WafBlockedError,
            ex.RateLimitError,
            ex.UpstreamSchemaError,
        ],
    )
    def test_every_error_is_a_trenit_error(self, cls: type[Exception]) -> None:
        assert issubclass(cls, ex.TrenitError)

    def test_timeout_is_a_connection_error(self) -> None:
        assert issubclass(ex.TrenitTimeoutError, ex.TrenitConnectionError)

    @pytest.mark.parametrize("cls", [ex.WafBlockedError, ex.RateLimitError])
    def test_waf_and_rate_limit_are_http_errors(self, cls: type[Exception]) -> None:
        assert issubclass(cls, ex.TrenitHttpError)

    def test_one_except_clause_catches_the_whole_library(self) -> None:
        for exc in (
            ex.TrenitTimeoutError("timed out"),
            ex.WafBlockedError(403, "https://x", "<html>"),
            ex.RateLimitError(429, "https://x", ""),
            ex.UpstreamSchemaError("unexpected"),
        ):
            with pytest.raises(ex.TrenitError):
                raise exc


class TestTrenitHttpError:
    def test_carries_status_url_and_body(self) -> None:
        err = ex.TrenitHttpError(502, "https://www.lefrecce.it/x", "bad gateway")
        assert err.status_code == 502
        assert err.url == "https://www.lefrecce.it/x"
        assert err.response_text == "bad gateway"
        assert str(err) == "HTTP 502 from https://www.lefrecce.it/x [bad gateway]"

    def test_message_truncates_long_bodies_but_keeps_them_intact_on_the_error(
        self,
    ) -> None:
        body = "x" * 1000
        err = ex.TrenitHttpError(500, "https://x", body)
        assert len(str(err)) < 400
        assert str(err).endswith(f"[{'x' * 200}...]")
        assert err.response_text == body

    def test_message_does_not_echo_html_pages(self) -> None:
        err = ex.TrenitHttpError(403, "https://x", "<html><body>" + "y" * 5000)
        assert "yyyy" not in str(err)
        assert "HTML body" in str(err)

    def test_waf_error_has_a_blocking_message(self) -> None:
        err = ex.WafBlockedError(403, "https://x/api", "Access Denied")
        assert "WAF" in str(err)
        assert "403" in str(err)
        assert err.status_code == 403


class TestRetryAfter:
    def test_delay_seconds(self) -> None:
        assert _parse_retry_after("30") == 30.0

    def test_delay_seconds_with_surrounding_space(self) -> None:
        assert _parse_retry_after("  7.5 ") == 7.5

    def test_http_date_is_converted_to_remaining_seconds(self) -> None:
        when = datetime.now(tz=UTC) + timedelta(seconds=120)
        assert _parse_retry_after(
            email.utils.format_datetime(when, usegmt=True)
        ) == pytest.approx(120, abs=2)

    def test_http_date_in_the_past_clamps_to_zero(self) -> None:
        when = datetime.now(tz=UTC) - timedelta(seconds=60)
        assert _parse_retry_after(email.utils.format_datetime(when, usegmt=True)) == 0.0

    @pytest.mark.parametrize(
        "value", [None, "", "soon", "Tue, 99 Foo 2026 00:00:00 GMT"]
    )
    def test_missing_or_malformed_value_gives_none(self, value: str | None) -> None:
        assert _parse_retry_after(value) is None

    def test_rate_limit_error_exposes_retry_after(self) -> None:
        headers = {"retry-after": "12"}
        err = ex.RateLimitError.from_headers(429, "https://x", "", headers)
        assert isinstance(err, ex.RateLimitError)
        assert err.status_code == 429
        assert err.retry_after == 12.0
        assert "retry after 12s" in str(err)

    def test_rate_limit_error_without_header(self) -> None:
        err = ex.RateLimitError.from_headers(429, "https://x", "", {})
        assert err.retry_after is None
        assert "retry after" not in str(err)


class TestUpstreamSchemaError:
    def test_keeps_the_offending_payload(self) -> None:
        payload = {"type": "ERROR", "message": "label.generic.error"}
        err = ex.UpstreamSchemaError("unexpected top-level object", payload=payload)
        assert err.payload == payload
        assert err.args == ("unexpected top-level object",)


class TestConnectionErrors:
    def test_carries_the_url(self) -> None:
        err = ex.TrenitTimeoutError("operation timed out", url="https://x")
        assert err.url == "https://x"
        assert err.args == ("operation timed out",)
