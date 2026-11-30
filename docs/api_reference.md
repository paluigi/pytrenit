# API reference

Everything pytrenit exposes, generated from its docstrings and type hints.

All of it can also be imported from the package root:

```python
from pytrenit import AsyncTrenitClient, TrenitClient
from pytrenit import FareOffer, Station, TrainSolution
from pytrenit import TrenitError
```

## Clients

::: pytrenit.client
    options:
      # The base class is an implementation detail.
      show_bases: false

## Models

::: pytrenit.models

## Transport

How requests reach Trenitalia: the resolved User-Agent, headers, proxy and
delays, and the sessions that send them.

::: pytrenit.transport

## Endpoints

The URLs, the request bodies, and how times are written.

::: pytrenit.endpoints

## Exceptions

::: pytrenit.exceptions
