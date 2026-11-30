# pytrenit

[![PyPI](https://img.shields.io/pypi/v/pytrenit)](https://pypi.org/project/pytrenit/)
[![Python versions](https://img.shields.io/pypi/pyversions/pytrenit)](https://pypi.org/project/pytrenit/)
[![License](https://img.shields.io/pypi/l/pytrenit)](LICENSE)
[![CI](https://github.com/paluigi/pytrenit/actions/workflows/ci.yml/badge.svg)](https://github.com/paluigi/pytrenit/actions/workflows/ci.yml)
[![Documentation](https://pytrenit.readthedocs.io/badge/?version=stable)](https://pytrenit.readthedocs.io/)

Typed Python client for Trenitalia's [le Frecce](https://www.lefrecce.it)
website API.

It searches stations and trains, and returns timetables, service classes,
fares and seat counts as validated Pydantic models, from both synchronous
and asynchronous code.

```python
from datetime import datetime

from pytrenit import TrenitClient

with TrenitClient() as client:
    trains = client.search_solutions(830008409, 830001700, datetime(2026, 11, 30, 8, 0))

for train in trains:
    print(
        train.departure_time.strftime("%H:%M"), train.train_number, train.min_price_eur
    )
```

```text
08:10 9516 85.9
08:20 9616 79.9
08:20 4098/18514/17828/2478 48.55
08:50 9618 79.9
```

## Features

- **Browser impersonation.** Requests carry the TLS and HTTP/2 fingerprint of a
  real desktop browser, through [curl_cffi](https://github.com/lexiforest/curl_cffi).
- **User-Agent rotation.** Each client picks a desktop Chrome, Edge or Safari
  User-Agent, with a matching TLS profile and matching request headers.
- **Polite by default.** A short random delay precedes every request.
- **Proxies.** HTTP, HTTPS and SOCKS5 proxies, with or without authentication.
- **Sync and async.** `TrenitClient` and `AsyncTrenitClient` with identical
  methods and results.
- **Typed and resilient.** Pydantic models, full type hints, and the original
  JSON kept on every model in `.raw`.

## Installation

Requires Python 3.11 or later.

```console
uv add pytrenit
```

or

```console
pip install pytrenit
```

## Usage

### Find a station

```python
with TrenitClient() as client:
    roma = next(
        station
        for station in client.search_stations("Termini")
        if station.display_name == "Roma Termini"
    )
```

Results are not ranked by how well they match, so match on `display_name`
rather than taking the first one.

### Search trains

```python
trains = client.search_solutions(
    roma.id, 830001700, datetime(2026, 11, 30, 8, 0), direct_only=True
)
for offer in trains[0].offers:
    print(offer.service_class, offer.fare_name, offer.price_eur)
```

One call returns at most ten trains, each with every fare on sale. Page
through a day with `offset`.

### Asynchronous

```python
from pytrenit import AsyncTrenitClient

async with AsyncTrenitClient() as client:
    trains = await client.search_solutions(roma.id, 830001700, departure)
```

### Proxies and delays

```python
with TrenitClient(
    proxy="http://user:pass@proxy.example.com:8080",
    delay_range=(1.0, 3.0),
) as client:
    ...
```

See the [anti-detection guide](https://pytrenit.readthedocs.io/en/stable/anti_detection/)
for User-Agents, headers, proxies and delays, and the
[documentation](https://pytrenit.readthedocs.io/) for everything else.

## Scope

pytrenit only reads timetables and fares. It does not book or buy tickets, and
it does not fetch seat maps.

## Development

The project is managed with [uv](https://docs.astral.sh/uv/), and its
documentation is built with [Zensical](https://zensical.org).

```console
uv sync --all-groups      # install everything
uv run pytest             # unit tests, no network
uv run pytest -m live     # smoke tests against the real API
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run zensical serve     # docs preview at http://localhost:8000
```

Releases are published to PyPI by pushing a `v*` tag whose version matches
`pyproject.toml`.

## License

[MIT](LICENSE)

## Disclaimer

This project is not affiliated with Trenitalia. It uses an undocumented,
unofficial API that can change or be withdrawn at any time. Use it in line
with Trenitalia's terms of service, and keep request volumes low.
