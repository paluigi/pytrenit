"""Tests for pytrenit.endpoints: URLs, payload builders and the datetime format."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from pytrenit.endpoints import (
    LOCATIONS_SEARCH_URL,
    MAX_SOLUTIONS_PER_PAGE,
    SITE_URL,
    TICKET_SOLUTIONS_URL,
    build_locations_search_params,
    build_solutions_payload,
    italy_timezone,
    to_italy,
)

NAIVE_WINTER = datetime(2026, 12, 20, 8, 0)

# The exact body that produced tests/fixtures/ticket_solutions.json.
RECORDED_BODY = {
    "departureLocationId": 830008409,
    "arrivalLocationId": 830001700,
    "departureTime": "2026-11-30T08:00:00.000+01:00",
    "adults": 1,
    "children": 0,
    "criteria": {
        "frecceOnly": False,
        "regionalOnly": False,
        "noChanges": False,
        "order": "DEPARTURE_DATE",
        "limit": 10,
        "offset": 0,
        "intercityOnly": False,
        "tourismOnly": False,
    },
    "advancedSearchRequest": {"bestFare": False, "bikeFilter": False},
}


class TestUrls:
    def test_site_and_endpoints(self) -> None:
        assert SITE_URL == "https://www.lefrecce.it"
        assert LOCATIONS_SEARCH_URL == (
            "https://www.lefrecce.it/Channels.Website.BFF.WEB/website/locations/search"
        )
        assert TICKET_SOLUTIONS_URL == (
            "https://www.lefrecce.it/Channels.Website.BFF.WEB/website/ticket/solutions"
        )


class TestLocationsSearch:
    def test_params_are_strings(self) -> None:
        assert build_locations_search_params("Roma Termini", 5) == {
            "name": "Roma Termini",
            "limit": "5",
        }

    def test_default_limit_is_ten(self) -> None:
        assert build_locations_search_params("Roma")["limit"] == "10"

    @pytest.mark.parametrize("query", ["", "   "])
    def test_a_blank_query_is_rejected(self, query: str) -> None:
        with pytest.raises(ValueError, match="query"):
            build_locations_search_params(query)

    @pytest.mark.parametrize("limit", [0, -1])
    def test_a_non_positive_limit_is_rejected(self, limit: int) -> None:
        with pytest.raises(ValueError, match="limit"):
            build_locations_search_params("Roma", limit)


class TestDepartureTime:
    def test_a_naive_winter_time_gets_the_cet_offset(self) -> None:
        payload = build_solutions_payload(
            origin_id=1, destination_id=2, departure_time=NAIVE_WINTER
        )
        assert payload["departureTime"] == "2026-12-20T08:00:00.000+01:00"

    def test_a_naive_summer_time_gets_the_cest_offset(self) -> None:
        payload = build_solutions_payload(
            origin_id=1, destination_id=2, departure_time=datetime(2026, 7, 20, 8, 0)
        )
        assert payload["departureTime"] == "2026-07-20T08:00:00.000+02:00"

    def test_the_day_clocks_change(self) -> None:
        assert to_italy(datetime(2026, 3, 29, 1, 30)).isoformat() == (
            "2026-03-29T01:30:00+01:00"
        )
        assert to_italy(datetime(2026, 3, 29, 3, 30)).isoformat() == (
            "2026-03-29T03:30:00+02:00"
        )

    def test_an_aware_time_is_converted_without_moving_the_instant(self) -> None:
        converted = to_italy(datetime(2026, 12, 20, 7, 0, tzinfo=UTC))
        assert converted.isoformat() == "2026-12-20T08:00:00+01:00"
        assert converted.utcoffset() is not None

    def test_milliseconds_are_always_present(self) -> None:
        payload = build_solutions_payload(
            origin_id=1, destination_id=2, departure_time=NAIVE_WINTER
        )
        assert payload["departureTime"].endswith(":00.000+01:00")

    def test_the_timezone_is_cached(self) -> None:
        assert italy_timezone() is italy_timezone()
        assert italy_timezone().key == "Europe/Rome"


class TestSolutionsPayload:
    def test_defaults_reproduce_the_recorded_request(self) -> None:
        payload = build_solutions_payload(
            origin_id=830008409,
            destination_id=830001700,
            departure_time=datetime(2026, 11, 30, 8, 0),
        )
        assert payload == RECORDED_BODY

    def test_the_payload_is_json_serializable(self) -> None:
        payload = build_solutions_payload(
            origin_id=1, destination_id=2, departure_time=NAIVE_WINTER
        )
        assert json.loads(json.dumps(payload)) == payload

    def test_the_filters_map_to_the_criteria_keys(self) -> None:
        criteria = build_solutions_payload(
            origin_id=1,
            destination_id=2,
            departure_time=NAIVE_WINTER,
            frecce_only=True,
            regional_only=True,
            direct_only=True,
        )["criteria"]
        assert criteria["frecceOnly"] is True
        assert criteria["regionalOnly"] is True
        assert criteria["noChanges"] is True

    def test_travellers_and_paging(self) -> None:
        payload = build_solutions_payload(
            origin_id=1,
            destination_id=2,
            departure_time=NAIVE_WINTER,
            adults=3,
            children=2,
            limit=5,
            offset=10,
        )
        assert payload["adults"] == 3
        assert payload["children"] == 2
        assert payload["criteria"]["limit"] == 5
        assert payload["criteria"]["offset"] == 10

    def test_the_page_size_is_capped_at_what_the_api_honours(self) -> None:
        assert MAX_SOLUTIONS_PER_PAGE == 10
        payload = build_solutions_payload(
            origin_id=1,
            destination_id=2,
            departure_time=NAIVE_WINTER,
            limit=MAX_SOLUTIONS_PER_PAGE,
        )
        assert payload["criteria"]["limit"] == 10

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("adults", 0),
            ("adults", 10),
            ("children", -1),
            ("children", 10),
            ("limit", 0),
            ("limit", 11),
            ("offset", -1),
        ],
    )
    def test_out_of_range_arguments_are_rejected(self, field: str, value: int) -> None:
        with pytest.raises(ValueError, match=field):
            build_solutions_payload(
                origin_id=1,
                destination_id=2,
                departure_time=NAIVE_WINTER,
                **{field: value},
            )
