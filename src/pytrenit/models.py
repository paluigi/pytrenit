"""Pydantic models for what Trenitalia returns, and the code that builds them.

The models are deliberately small. Trenitalia adds fields without notice, so
unknown keys are ignored and every model keeps the object it was built from in
``raw``. Only a change that leaves pytrenit unable to describe an object at
all raises [`UpstreamSchemaError`][pytrenit.exceptions.UpstreamSchemaError].
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from pytrenit.endpoints import to_italy
from pytrenit.exceptions import UpstreamSchemaError

__all__ = [
    "BaseTrenitModel",
    "FareOffer",
    "SolutionsPage",
    "Station",
    "TrainSolution",
    "solutions_from_payload",
    "stations_from_payload",
]

_ModelT = TypeVar("_ModelT", bound=BaseModel)

#: ``availableAmount`` of an offer on a train that has no numbered seats.
_UNNUMBERED_SEATS = 32767

#: Spellings of the euro seen in a price's ``currency``.
_EURO = frozenset({"€", "EUR"})


class BaseTrenitModel(BaseModel):
    """Base of every pytrenit model.

    Attributes:
        raw: The JSON object the model was built from, exactly as Trenitalia
            sent it. Fields pytrenit does not model are only in there.
    """

    model_config = ConfigDict(extra="ignore")

    raw: dict[str, Any] = Field(default_factory=dict)


class Station(BaseTrenitModel):
    """A station, or a group of stations sold as one.

    Attributes:
        id: Trenitalia's numeric id, to pass to a train search.
        name: Name as Trenitalia stores it.
        display_name: Name as the website shows it.
        multistation: True when this is a group of stations, such as
            "Milano ( Tutte Le Stazioni )", rather than a single station.
    """

    id: int
    name: str
    display_name: str
    multistation: bool = False


class FareOffer(BaseTrenitModel):
    """One fare on sale for a journey.

    Attributes:
        service_class: Service level the fare is for, such as ``"STANDARD"``,
            ``"PREMIUM"`` or ``"EXECUTIVE"``.
        fare_name: Name of the fare within its service class, such as
            ``"BASE"`` or ``"Economy"``.
        price_eur: Price in euro, or ``None`` when the fare is sold out or
            priced in another currency.
        available_seats: Seats left at this fare, or ``None`` when unknown.
            Trenitalia reports ``32767`` for trains without numbered seats,
            which pytrenit reports as ``None``.
        is_available: False when the fare is sold out.
    """

    service_class: str
    fare_name: str
    price_eur: float | None = None
    available_seats: int | None = None
    is_available: bool = False


class TrainSolution(BaseTrenitModel):
    """One way of making a journey, with every fare offered for it.

    Attributes:
        solution_id: Trenitalia's id of the solution. It changes from one
            search to the next even for the same train: treat it as opaque.
        train_number: Number of the train, or of each train separated by a
            ``"/"`` when the journey has changes.
        train_category: Trenitalia's code for the type of train, such as
            ``"FR"`` for a Frecciarossa or ``"REG"`` for a regional train,
            with one code per train when the journey has changes.
        origin: Name of the departure station.
        destination: Name of the arrival station.
        departure_time: Departure, with its ``Europe/Rome`` offset.
        arrival_time: Arrival, with its ``Europe/Rome`` offset.
        duration_minutes: Journey length in minutes.
        transfers: Number of changes of train.
        min_price_eur: Cheapest price in euro across the fares on offer, or
            ``None`` when none is for sale.
        offers: Every fare offered, across all service classes, in the order
            Trenitalia lists them. Empty when nothing is on sale.
    """

    solution_id: str
    train_number: str
    train_category: str
    origin: str
    destination: str
    departure_time: datetime
    arrival_time: datetime
    duration_minutes: int | None = None
    transfers: int = 0
    min_price_eur: float | None = None
    offers: list[FareOffer] = Field(default_factory=list)

    @field_validator("departure_time", "arrival_time", mode="before")
    @classmethod
    def _read_bare_times_as_italian(cls, value: object) -> object:
        """Accept Trenitalia's ISO-8601 strings, reading a bare time as Italian."""
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return value
        if isinstance(value, datetime):
            return to_italy(value)
        return value


class SolutionsPage(BaseTrenitModel):
    """What one train search returned, before the client unpacks it.

    Attributes:
        search_id: Trenitalia's id of the search, or ``None`` when absent.
        cart_id: Trenitalia's id of the shopping cart the search opened, or
            ``None`` when absent.
        solutions: The solutions in this page.
    """

    search_id: str | None = None
    cart_id: str | None = None
    solutions: list[TrainSolution] = Field(default_factory=list)


def stations_from_payload(payload: object) -> list[Station]:
    """Build the stations of a station search response.

    Args:
        payload: The decoded JSON of the response.

    Returns:
        One [`Station`][pytrenit.models.Station] per element of the response.

    Raises:
        UpstreamSchemaError: If the response is not an array of station
            objects, or Trenitalia reported an error.
    """
    _reject_error_object(payload, "station search")
    if not isinstance(payload, list):
        raise UpstreamSchemaError(
            f"station search: expected a JSON array of stations, got"
            f" {_type_name(payload)}",
            payload=payload,
        )
    stations = []
    for index, item in enumerate(payload):
        where = f"stations[{index}]"
        if not isinstance(item, Mapping):
            raise UpstreamSchemaError(
                f"{where}: expected a station object, got {_type_name(item)}",
                payload=item,
            )
        data = dict(item)
        data["display_name"] = _text(item.get("displayName")) or _text(item.get("name"))
        data["raw"] = item
        stations.append(_build(Station, data, where))
    return stations


def solutions_from_payload(payload: object) -> SolutionsPage:
    """Build the result of a train search response.

    Args:
        payload: The decoded JSON of the response. Trenitalia returns an
            object holding ``searchId``, ``cartId`` and a ``solutions`` array;
            a bare array is accepted too.

    Returns:
        The page, with one [`TrainSolution`][pytrenit.models.TrainSolution] per
        element of ``solutions``.

    Raises:
        UpstreamSchemaError: If the response has neither shape, a solution
            lacks a field pytrenit needs, or Trenitalia reported an error.
    """
    _reject_error_object(payload, "train search")
    page = SolutionsPage()
    if isinstance(payload, list):
        elements: list[Any] = payload
        page.raw = {"solutions": payload}
    elif isinstance(payload, Mapping) and isinstance(payload.get("solutions"), list):
        elements = payload["solutions"]
        page.search_id = _text(payload.get("searchId"))
        page.cart_id = _text(payload.get("cartId"))
        page.raw = dict(payload)
    else:
        raise UpstreamSchemaError(
            f"train search: expected an object with a 'solutions' array, got"
            f" {_type_name(payload)}",
            payload=payload,
        )
    page.solutions = [
        _solution_from_payload(element, f"solutions[{index}]")
        for index, element in enumerate(elements)
    ]
    return page


def _solution_from_payload(element: object, where: str) -> TrainSolution:
    """Build one TrainSolution from one element of the ``solutions`` array."""
    if not isinstance(element, Mapping):
        raise UpstreamSchemaError(
            f"{where}: expected a solution object, got {_type_name(element)}",
            payload=element,
        )
    solution = element.get("solution")
    if not isinstance(solution, Mapping):
        raise UpstreamSchemaError(
            f"{where}: expected a 'solution' object, got {_type_name(solution)}",
            payload=element,
        )

    trains = _mappings(solution.get("trains"))
    nodes = _list(solution.get("nodes"))
    if not trains:
        # Older responses list each leg's train only under its node.
        trains = [
            train
            for node in nodes
            if isinstance(node, Mapping)
            for train in _mappings([node.get("train")])
        ]

    path = f"{where}.solution"
    departure = _time(solution.get("departureTime"), f"{path}.departureTime", element)
    arrival = _time(solution.get("arrivalTime"), f"{path}.arrivalTime", element)
    span = arrival - departure
    offers = _offers_from_payload(element, f"{where}.grids")
    min_price = _euro_amount(solution.get("price"))
    if min_price is None:
        on_sale: list[float] = []
        for offer in offers:
            price = offer.price_eur
            if offer.is_available and price is not None:
                on_sale.append(price)
        min_price = min(on_sale) if on_sale else None

    data: dict[str, Any] = {
        "solution_id": _required_text(solution.get("id"), f"{path}.id", element),
        "train_number": _join(
            train.get("name") or train.get("description") for train in trains
        ),
        "train_category": _join(
            train.get("acronym")
            or train.get("trainCategory")
            or train.get("denomination")
            for train in trains
        ),
        "origin": _required_text(solution.get("origin"), f"{path}.origin", element),
        "destination": _required_text(
            solution.get("destination"), f"{path}.destination", element
        ),
        "departure_time": departure,
        "arrival_time": arrival,
        "duration_minutes": (
            round(span.total_seconds() / 60) if span.total_seconds() >= 0 else None
        ),
        "transfers": (max(len(nodes) - 1, 0) if nodes else max(len(trains) - 1, 0)),
        "min_price_eur": min_price,
        "offers": offers,
        "raw": element,
    }
    return _build(TrainSolution, data, where)


def _offers_from_payload(element: Mapping[str, Any], where: str) -> list[FareOffer]:
    """Flatten ``grids[].services[].offers[]`` into one list of FareOffer."""
    offers: list[FareOffer] = []
    grids = _list(element.get("grids"))
    for grid_index, grid in enumerate(grids):
        if not isinstance(grid, Mapping):
            raise UpstreamSchemaError(
                f"{where}[{grid_index}]: expected an object, got {_type_name(grid)}",
                payload=grid,
            )
        services = _list(grid.get("services"))
        for service_index, service in enumerate(services):
            if not isinstance(service, Mapping):
                raise UpstreamSchemaError(
                    f"{where}[{grid_index}].services[{service_index}]: expected"
                    f" an object, got {_type_name(service)}",
                    payload=service,
                )
            offers_of_service = _list(service.get("offers"))
            for offer_index, offer in enumerate(offers_of_service):
                offer_where = (
                    f"{where}[{grid_index}].services[{service_index}]"
                    f".offers[{offer_index}]"
                )
                if not isinstance(offer, Mapping):
                    raise UpstreamSchemaError(
                        f"{offer_where}: expected an object, got {_type_name(offer)}",
                        payload=offer,
                    )
                service_class = _text(offer.get("serviceName")) or _text(
                    service.get("name")
                )
                if service_class is None:
                    raise UpstreamSchemaError(
                        f"{offer_where}: expected 'serviceName' or a service 'name'",
                        payload=offer,
                    )
                fare_name = _text(offer.get("name"))
                if fare_name is None:
                    raise UpstreamSchemaError(
                        f"{offer_where}: expected a fare 'name'", payload=offer
                    )
                offers.append(
                    _build(
                        FareOffer,
                        {
                            "service_class": service_class,
                            "fare_name": fare_name,
                            "price_eur": _euro_amount(offer.get("price")),
                            "available_seats": _seats(offer.get("availableAmount")),
                            "is_available": offer.get("status") == "SALEABLE",
                            "raw": offer,
                        },
                        offer_where,
                    )
                )
    return offers


def _build(model: type[_ModelT], data: dict[str, Any], where: str) -> _ModelT:
    """Validate a model, or raise an error that names the offending field."""
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise UpstreamSchemaError(
            f"{where}: {problems}", payload=data.get("raw")
        ) from exc


def _reject_error_object(payload: object, what: str) -> None:
    """Turn Trenitalia's application-level error body into an exception."""
    if isinstance(payload, Mapping) and payload.get("type") == "ERROR":
        message = _text(payload.get("message")) or "no message"
        raise UpstreamSchemaError(
            f"{what}: Trenitalia reported an error ({message})", payload=payload
        )


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _mappings(value: object) -> list[Mapping[str, Any]]:
    """The mappings in a list, skipping anything that is not one."""
    return [item for item in _list(value) if isinstance(item, Mapping)]


def _type_name(value: object) -> str:
    return type(value).__name__ if value is not None else "null"


def _short(value: object) -> str:
    return repr(value)[:80]


def _text(value: object) -> str | None:
    """A non-empty string form of a value, or ``None``."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return text or None


def _required_text(value: object, where: str, payload: object) -> str:
    text = _text(value)
    if text is None:
        raise UpstreamSchemaError(
            f"{where}: expected a non-empty string, got {_short(value)}",
            payload=payload,
        )
    return text


def _join(parts: Iterable[object]) -> str:
    return "/".join(str(part) for part in parts if _text(part))


def _number(value: object) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _euro_amount(price: object) -> float | None:
    """The amount of a price object, when it is in euro."""
    if not isinstance(price, Mapping):
        return None
    amount = _number(price.get("amount"))
    if amount is None:
        return None
    currency = price.get("currency")
    if currency is not None and str(currency).strip().upper() not in _EURO:
        return None
    return float(amount)


def _seats(value: object) -> int | None:
    amount = _number(value)
    if amount is None or amount < 0 or amount == _UNNUMBERED_SEATS:
        return None
    return int(amount)


def _time(value: object, where: str, payload: object) -> datetime:
    """Read one of Trenitalia's ISO-8601 datetimes."""
    if isinstance(value, str):
        try:
            return to_italy(datetime.fromisoformat(value))
        except ValueError:
            pass
    raise UpstreamSchemaError(
        f"{where}: expected an ISO-8601 datetime, got {_short(value)}",
        payload=payload,
    )
