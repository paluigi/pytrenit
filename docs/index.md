# pytrenit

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

=== "uv"

    ```console
    uv add pytrenit
    ```

=== "pip"

    ```console
    pip install pytrenit
    ```

## What it does not do

pytrenit only reads timetables and fares. It does not book or buy tickets, and
it does not fetch seat maps.

!!! warning "Unofficial and unsupported by Trenitalia"
    pytrenit talks to the API behind Trenitalia's website. That API is
    undocumented and can change or be withdrawn at any time. pytrenit is not
    affiliated with Trenitalia, and using it is subject to Trenitalia's terms
    of service. Keep request volumes low.

## Where to go next

- [Quickstart](quickstart.md) for the first calls.
- [Anti-detection](anti_detection.md) for User-Agents, headers, proxies and delays.
- [API reference](api_reference.md) for every class and method.
