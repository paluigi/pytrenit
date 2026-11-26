"""Tests for pytrenit.models, mostly against the captured API responses."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from conftest import load_fixture
from pytrenit.endpoints import italy_timezone
from pytrenit.exceptions import UpstreamSchemaError
from pytrenit.models import (
    FareOffer,
    Station,
    TrainSolution,
    solutions_from_payload,
    stations_from_payload,
)

CAPTURE = load_fixture("ticket_solutions.json")
STATIONS = load_fixture("locations_search.json")
ERROR_BODY = load_fixture("ticket_solutions_error.json")
ROME = italy_timezone()


def make_element(**overrides: Any) -> dict[str, Any]:
    """A minimal but realistic ``solutions[]`` element, ready to be mutated."""
    element: dict[str, Any] = {
        "solution": {
            "id": "sol-1",
            "origin": "Roma Termini",
            "destination": "Milano Centrale",
            "departureTime": "2026-11-30T08:00:00.000+01:00",
            "arrivalTime": "2026-11-30T10:30:00.000+01:00",
            "duration": "2h 30min",
            "status": "SALEABLE",
            "trains": [
                {
                    "name": "9500",
                    "acronym": "FR",
                    "trainCategory": "Frecciarossa",
                    "description": "9500",
                }
            ],
            "nodes": [{"train": {"name": "9500", "acronym": "FR"}}],
            "price": {"currency": "€", "amount": 9.9},
        },
        "grids": [
            {
                "services": [
                    {
                        "id": 30005,
                        "name": "STANDARD",
                        "offers": [make_offer()],
                    }
                ]
            }
        ],
    }
    element.update(overrides)
    return element


def make_offer(**overrides: Any) -> dict[str, Any]:
    offer: dict[str, Any] = {
        "offerId": 1,
        "serviceId": 30005,
        "serviceName": "STANDARD",
        "name": "BASE",
        "price": {"currency": "€", "amount": 9.9},
        "availableAmount": 5,
        "status": "SALEABLE",
    }
    offer.update(overrides)
    return offer


def one_solution(element: Any) -> TrainSolution:
    return solutions_from_payload({"solutions": [element]}).solutions[0]


def one_offer(offer: dict[str, Any]) -> FareOffer:
    element = make_element()
    element["grids"][0]["services"][0]["offers"] = [offer]
    return one_solution(element).offers[0]


def captured(index: int) -> TrainSolution:
    """One solution of the live capture, parsed afresh."""
    return one_solution(copy.deepcopy(CAPTURE["solutions"][index]))


class TestStation:
    def test_the_capture_gives_one_station_per_element(self) -> None:
        stations = stations_from_payload(STATIONS)
        assert len(stations) == 10
        assert all(station.display_name.startswith("Milano") for station in stations)

    def test_a_real_station(self) -> None:
        centrale = stations_from_payload(STATIONS)[1]
        assert centrale == Station(
            id=830001700,
            name="Milano Centrale",
            display_name="Milano Centrale",
            multistation=False,
            raw=STATIONS[1],
        )

    def test_a_group_of_stations_is_flagged(self) -> None:
        group = stations_from_payload(STATIONS)[0]
        assert group.id == 830001650
        assert group.multistation is True

    def test_unmodelled_fields_live_in_raw(self) -> None:
        station = stations_from_payload(STATIONS)[1]
        assert station.raw == STATIONS[1]
        assert station.raw["timezone"] == "Europe/Rome"
        assert station.raw["centroidId"] == 830001650
        assert not hasattr(station, "timezone")

    def test_display_name_falls_back_to_name(self) -> None:
        station = stations_from_payload([{"id": 7, "name": "Roma Tuscolana"}])[0]
        assert station.display_name == "Roma Tuscolana"

    def test_an_empty_response_gives_no_stations(self) -> None:
        assert stations_from_payload([]) == []

    def test_a_station_without_id_is_rejected(self) -> None:
        with pytest.raises(UpstreamSchemaError, match=r"stations\[0\]: id"):
            stations_from_payload([{"name": "Roma"}])

    def test_an_element_that_is_not_an_object_is_rejected(self) -> None:
        with pytest.raises(UpstreamSchemaError, match=r"stations\[1\]"):
            stations_from_payload([STATIONS[0], "Milano"])

    @pytest.mark.parametrize("payload", [{"a": 1}, "x", None, 42])
    def test_a_response_that_is_not_an_array_is_rejected(self, payload: Any) -> None:
        with pytest.raises(UpstreamSchemaError, match="array"):
            stations_from_payload(payload)

    def test_an_error_body_becomes_a_schema_error(self) -> None:
        with pytest.raises(UpstreamSchemaError, match=r"label\.generic\.error") as info:
            stations_from_payload(ERROR_BODY)
        assert info.value.payload == ERROR_BODY

    def test_direct_construction(self) -> None:
        station = Station(id=1, name="x", display_name="X")
        assert station.multistation is False
        assert station.raw == {}

    def test_unknown_fields_are_ignored(self) -> None:
        station = Station.model_validate(
            {"id": 1, "name": "x", "display_name": "X", "addedTomorrow": True}
        )
        assert station.id == 1
        assert "addedTomorrow" not in station.model_dump()

    def test_a_required_field_is_still_required(self) -> None:
        with pytest.raises(ValidationError):
            Station(id=1, name="x")


class TestFareOffer:
    def test_a_real_offer(self) -> None:
        offer = captured(0).offers[0]
        assert offer == FareOffer(
            service_class="STANDARD",
            fare_name="BASE",
            price_eur=95.0,
            available_seats=132,
            is_available=True,
            raw=CAPTURE["solutions"][0]["grids"][0]["services"][0]["offers"][0],
        )

    def test_offers_keep_the_order_of_the_response(self) -> None:
        assert [offer.service_class for offer in captured(0).offers] == [
            "STANDARD",
            "STANDARD",
            "PREMIUM",
            "PREMIUM",
            "BUSINESS",
            "BUSINESS",
            "BUSINESS AREA SILENZIO",
            "BUSINESS AREA SILENZIO",
            "BUSINESS SALOTTINO",
            "BUSINESS SALOTTINO",
            "EXECUTIVE",
            "EXECUTIVE",
        ]
        assert [offer.fare_name for offer in captured(0).offers][:2] == [
            "BASE",
            "Economy",
        ]

    def test_a_sold_out_offer_has_no_price(self) -> None:
        sold_out = next(o for o in captured(1).offers if not o.is_available)
        assert sold_out.price_eur is None
        assert sold_out.available_seats == 0

    def test_unnumbered_seats_are_unknown(self) -> None:
        regional = captured(2).offers[0]
        assert regional.available_seats is None
        assert regional.price_eur == 48.55

    def test_accented_names_survive(self) -> None:
        regional = captured(2).offers[0]
        assert regional.service_class == "2ª CLASSE"
        assert regional.fare_name == "ORDINARIA"

    @pytest.mark.parametrize(
        ("price", "expected"),
        [
            ({"currency": "€", "amount": 10}, 10.0),
            ({"currency": "EUR", "amount": 10.5}, 10.5),
            ({"amount": 10}, 10.0),
            ({"currency": "CHF", "amount": 10}, None),
            ({"currency": "€", "amount": None}, None),
            (None, None),
            ("9.90", None),
        ],
    )
    def test_only_euro_prices_are_reported(
        self, price: Any, expected: float | None
    ) -> None:
        assert one_offer(make_offer(price=price)).price_eur == expected

    @pytest.mark.parametrize(
        ("amount", "expected"),
        [(1, 1), (0, 0), (32767, None), (None, None), (-5, None)],
    )
    def test_seat_counts(self, amount: Any, expected: int | None) -> None:
        assert one_offer(make_offer(availableAmount=amount)).available_seats == (
            expected
        )

    def test_service_class_falls_back_to_the_service_name(self) -> None:
        element = make_element()
        service = element["grids"][0]["services"][0]
        service["offers"] = [make_offer(serviceName=None)]
        assert one_solution(element).offers[0].service_class == "STANDARD"

    def test_an_offer_without_any_service_name_is_rejected(self) -> None:
        element = make_element()
        service = element["grids"][0]["services"][0]
        service.pop("name")
        service["offers"] = [make_offer(serviceName=None)]
        with pytest.raises(UpstreamSchemaError, match=r"offers\[0\].*serviceName"):
            one_solution(element)

    def test_an_offer_without_a_fare_name_is_rejected(self) -> None:
        with pytest.raises(UpstreamSchemaError, match=r"offers\[0\].*'name'"):
            one_offer(make_offer(name=None))

    def test_an_offer_that_is_not_an_object_is_rejected(self) -> None:
        element = make_element()
        element["grids"][0]["services"][0]["offers"] = ["BASE"]
        with pytest.raises(UpstreamSchemaError, match=r"offers\[0\]"):
            one_solution(element)


class TestTrainSolution:
    def test_a_direct_high_speed_train(self) -> None:
        first = captured(0)
        assert first == TrainSolution(
            solution_id=CAPTURE["solutions"][0]["solution"]["id"],
            train_number="9516",
            train_category="FR",
            origin="Roma Termini",
            destination="Milano Centrale",
            departure_time=datetime(2026, 11, 30, 8, 10, tzinfo=ROME),
            arrival_time=datetime(2026, 11, 30, 11, 50, tzinfo=ROME),
            duration_minutes=220,
            transfers=0,
            min_price_eur=85.9,
            offers=first.offers,
            raw=CAPTURE["solutions"][0],
        )

    def test_a_journey_with_changes_lists_every_train(self) -> None:
        regional = captured(2)
        assert regional.train_number == "4098/18514/17828/2478"
        assert regional.train_category == "RV/RE/RE/RV"
        assert regional.transfers == 3
        assert regional.duration_minutes == 625

    def test_a_journey_with_nothing_on_sale(self) -> None:
        nothing = captured(6)
        assert nothing.min_price_eur is None
        assert nothing.offers == []
        assert nothing.train_number == "4152/3922/2482"
        assert nothing.transfers == 2

    def test_times_carry_the_italian_offset(self) -> None:
        first = captured(0)
        assert first.departure_time.utcoffset() == first.arrival_time.utcoffset()
        assert first.departure_time.isoformat() == "2026-11-30T08:10:00+01:00"

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("2026-11-30T08:00:00", datetime(2026, 11, 30, 8, 0, tzinfo=ROME)),
            ("2026-11-30T08:00:00.000", datetime(2026, 11, 30, 8, 0, tzinfo=ROME)),
            ("2026-11-30T07:00:00Z", datetime(2026, 11, 30, 8, 0, tzinfo=ROME)),
            (
                "2026-11-30T09:00:00+02:00",
                datetime(2026, 11, 30, 8, 0, tzinfo=ROME),
            ),
        ],
    )
    def test_any_iso_8601_form_is_read_as_italian_time(
        self, value: str, expected: datetime
    ) -> None:
        element = make_element()
        element["solution"]["departureTime"] = value
        assert one_solution(element).departure_time == expected

    def test_raw_is_the_whole_element(self) -> None:
        first = captured(0)
        assert first.raw == CAPTURE["solutions"][0]
        assert "canShowSeatMap" in first.raw
        assert first.raw["grids"][0]["canShowSeatMap"] is True

    def test_transfers_are_counted_from_the_trains_when_nodes_are_missing(
        self,
    ) -> None:
        element = make_element()
        element["solution"].pop("nodes")
        element["solution"]["trains"].append({"name": "2222", "acronym": "REG"})
        solution = one_solution(element)
        assert solution.transfers == 1
        assert solution.train_number == "9500/2222"
        assert solution.train_category == "FR/REG"

    def test_the_train_is_read_from_its_node_when_trains_is_missing(self) -> None:
        element = make_element()
        element["solution"].pop("trains")
        solution = one_solution(element)
        assert solution.train_number == "9500"
        assert solution.train_category == "FR"
        assert solution.transfers == 0

    def test_category_falls_back_to_the_long_name(self) -> None:
        element = make_element()
        element["solution"]["trains"][0].pop("acronym")
        assert one_solution(element).train_category == "Frecciarossa"

    def test_a_solution_no_train_is_known_for_still_parses(self) -> None:
        element = make_element()
        element["solution"]["trains"] = []
        element["solution"]["nodes"] = []
        solution = one_solution(element)
        assert solution.train_number == ""
        assert solution.train_category == ""
        assert solution.transfers == 0

    @pytest.mark.parametrize("key", ["id", "origin", "destination"])
    def test_missing_text_fields_are_rejected(self, key: str) -> None:
        element = make_element()
        element["solution"].pop(key)
        with pytest.raises(
            UpstreamSchemaError, match=rf"solutions\[0\]\.solution.*{key}"
        ):
            one_solution(element)

    @pytest.mark.parametrize("key", ["departureTime", "arrivalTime"])
    def test_missing_times_are_rejected(self, key: str) -> None:
        element = make_element()
        element["solution"].pop(key)
        with pytest.raises(
            UpstreamSchemaError, match=rf"solutions\[0\]\.solution\.{key}"
        ):
            one_solution(element)

    def test_an_unreadable_time_is_rejected(self) -> None:
        element = make_element()
        element["solution"]["departureTime"] = "tomorrow morning"
        with pytest.raises(UpstreamSchemaError, match="ISO-8601"):
            one_solution(element)

    def test_no_duration_when_arrival_precedes_departure(self) -> None:
        element = make_element()
        element["solution"]["departureTime"] = "2026-11-30T11:00:00.000+01:00"
        assert one_solution(element).duration_minutes is None

    def test_the_cheapest_offer_is_used_when_the_solution_has_no_price(
        self,
    ) -> None:
        element = make_element()
        element["solution"]["price"] = None
        element["grids"][0]["services"][0]["offers"] = [
            make_offer(price={"currency": "€", "amount": 50.0}),
            make_offer(price={"currency": "€", "amount": 1.0}, status="SOLD_OUT"),
            make_offer(price={"currency": "€", "amount": 20.0}),
        ]
        assert one_solution(element).min_price_eur == 20.0

    def test_an_element_without_a_solution_is_rejected(self) -> None:
        with pytest.raises(UpstreamSchemaError, match="'solution'"):
            one_solution({"grids": []})

    def test_an_element_that_is_not_an_object_is_rejected(self) -> None:
        with pytest.raises(UpstreamSchemaError, match=r"solutions\[0\]"):
            one_solution(None)

    def test_the_error_names_the_offending_solution(self) -> None:
        elements = [make_element(), make_element(), {"solution": {}}]
        with pytest.raises(UpstreamSchemaError, match=r"solutions\[2\]"):
            solutions_from_payload({"solutions": elements})

    def test_direct_construction_accepts_the_wire_format(self) -> None:
        solution = TrainSolution.model_validate(
            {
                "solution_id": "s",
                "train_number": "1",
                "train_category": "REG",
                "origin": "A",
                "destination": "B",
                "departure_time": "2026-11-30T08:00:00.000+01:00",
                "arrival_time": datetime(2026, 11, 30, 9, 0, tzinfo=UTC),
                "offers": [],
            }
        )
        assert solution.departure_time == datetime(2026, 11, 30, 8, 0, tzinfo=ROME)
        assert solution.arrival_time.isoformat() == "2026-11-30T10:00:00+01:00"


class TestSolutionsPage:
    def test_the_capture_gives_one_solution_per_element(self) -> None:
        page = solutions_from_payload(CAPTURE)
        assert len(page.solutions) == 10

    def test_the_wrapper_identifiers_are_kept(self) -> None:
        page = solutions_from_payload(CAPTURE)
        assert page.search_id == CAPTURE["searchId"]
        assert page.cart_id == CAPTURE["cartId"]

    def test_solutions_keep_the_order_of_the_response(self) -> None:
        page = solutions_from_payload(CAPTURE)
        assert [s.solution_id for s in page.solutions] == [
            element["solution"]["id"] for element in CAPTURE["solutions"]
        ]

    def test_the_wrapper_fields_are_in_raw(self) -> None:
        page = solutions_from_payload(CAPTURE)
        assert page.raw == CAPTURE
        assert page.raw["essentialServices"] is False

    def test_a_bare_array_is_accepted(self) -> None:
        page = solutions_from_payload([make_element()])
        assert len(page.solutions) == 1
        assert page.search_id is None
        assert page.cart_id is None

    def test_an_empty_page(self) -> None:
        assert solutions_from_payload({"solutions": []}).solutions == []

    @pytest.mark.parametrize("payload", [{"a": 1}, "x", None])
    def test_an_unexpected_shape_is_rejected(self, payload: Any) -> None:
        with pytest.raises(UpstreamSchemaError, match="solutions"):
            solutions_from_payload(payload)

    def test_an_error_body_becomes_a_schema_error(self) -> None:
        with pytest.raises(UpstreamSchemaError, match=r"label\.generic\.error"):
            solutions_from_payload(ERROR_BODY)

    def test_parsing_leaves_the_payload_untouched(self) -> None:
        before = copy.deepcopy(CAPTURE)
        solutions_from_payload(CAPTURE)
        assert before == CAPTURE
