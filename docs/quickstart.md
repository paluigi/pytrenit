# Quickstart

Both clients work the same way, so every example below exists in a
synchronous and an asynchronous form. The asynchronous one is:

```python
from pytrenit import AsyncTrenitClient

async with AsyncTrenitClient() as client:
    stations = await client.search_stations("Roma Termini")
```

All the output shown on this page is what Trenitalia returned on
26 November 2026.

## A first search

Find a station by name, then search trains leaving from it.

```python
from datetime import datetime

from pytrenit import TrenitClient

with TrenitClient() as client:
    roma = next(
        station
        for station in client.search_stations("Termini")
        if station.display_name == "Roma Termini"
    )
    trains = client.search_solutions(
        roma.id,
        830001700,
        datetime(2026, 11, 30, 8, 0),  # (1)!
    )

for train in trains:
    print(
        train.departure_time.strftime("%H:%M"),
        train.train_category,
        train.train_number,
        train.min_price_eur,
    )
```

1. `830001700` is Milano Centrale. A naive datetime is read as Italian local
   time.

```text
08:10 FR 9516 85.9
08:20 FR 9616 79.9
08:20 RV/RE/RE/RV 4098/18514/17828/2478 48.55
08:50 FR 9618 79.9
```

Later snippets reuse `client` and `roma`, so keep them inside the `with`
block.

## Find a station

`search_stations` takes a name and returns matching stations, each with the
numeric id a train search needs.

```python
for station in client.search_stations("Termini", limit=3):
    print(station.id, station.display_name, station.multistation)
```

```text
830012014 Termini Imerese False
830012209 Acquaviva-Casteltermini False
830008409 Roma Termini False
```

The results are not ranked by how well they match: "Roma Termini" comes last
here. Match on `display_name` rather than taking the first result, as the
first search above does.

An entry with `multistation` set to `True`, such as
"Milano ( Tutte Le Stazioni )", is a group of stations sold as one origin or
destination.

## Search trains

`search_solutions` takes two station ids and a departure time. It returns the
trains leaving at or after that time, soonest first.

A journey with changes lists every train, separated by `/` in
`train_number` and `train_category`, and counts them in `transfers`.

### Compare fares

Each solution carries every fare on sale for it, across all service classes:

```python
for offer in trains[0].offers:
    print(offer.service_class, offer.fare_name, offer.price_eur, offer.available_seats)
```

```text
STANDARD BASE 95.0 132
STANDARD Economy 85.9 132
PREMIUM BASE 112.0 16
PREMIUM Economy 94.9 16
...
```

A fare that is sold out has `is_available` set to `False` and no price. A
journey with nothing on sale has an empty `offers` list. `available_seats` is
`None` when the train has no numbered seats.

### Narrow the search

```python
trains = client.search_solutions(
    roma.id,
    830001700,
    datetime(2026, 11, 30, 8, 0),
    adults=2,
    children=1,
    frecce_only=True,  # only Frecciarossa, Frecciargento and Frecciabianca
    direct_only=True,  # no changes of train
)
```

`regional_only=True` keeps only regional trains.

### Page through the day

One call returns at most ten solutions. Trenitalia ignores a larger `limit`,
so ask for the next page with `offset`.

```python
departure = datetime(2026, 11, 30, 8, 0)
first_page = client.search_solutions(roma.id, 830001700, departure)
next_page = client.search_solutions(roma.id, 830001700, departure, offset=10)
```

Stop when a page comes back empty.

## Look at what Trenitalia actually sent

Every model keeps the JSON object it was built from in `.raw`. Use it for
anything pytrenit does not model.

```python
train = trains[0]
train.raw["canShowSeatMap"]  # whether Trenitalia offers a seat map
train.raw["solution"]["status"]  # "SALEABLE", "INHIBITED", ...
train.offers[0].raw["canRefund"]  # whether the fare is refundable
```

## Handle errors

Everything pytrenit raises derives from `TrenitError`.

```python
from pytrenit import RateLimitError, WafBlockedError

try:
    trains = client.search_solutions(roma.id, 830001700, departure)
except WafBlockedError:
    ...  # the firewall refused the request: slow down, or use a proxy
except RateLimitError as error:
    ...  # too many requests: error.retry_after is the advised wait in seconds
```

| Error | Meaning |
|---|---|
| `WafBlockedError` | The firewall refused the request, with a 403 or a challenge page. |
| `RateLimitError` | Trenitalia throttled the request. `retry_after` holds the advised wait. |
| `TrenitHttpError` | Any other unexpected HTTP status. |
| `UpstreamSchemaError` | The API answered successfully, but not with the JSON pytrenit expected. |
| `TrenitTimeoutError` | The server did not answer within `timeout` seconds. |
| `TrenitConnectionError` | No response arrived at all, for example because a proxy is down. |

Invalid arguments raise `ValueError` before anything is sent.

## Next steps

The [anti-detection guide](anti_detection.md) explains how pytrenit presents
itself to Trenitalia, and how to change that with proxies, custom headers and
delays.
