"""Live smoke tests against the real Trenitalia API.

They are excluded from the default run because they need the network and
they are at the mercy of Trenitalia's firewall. Run them with:

    uv run pytest -m live
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from pytrenit import AsyncTrenitClient, TrenitClient

pytestmark = pytest.mark.live

ROMA_TERMINI = 830008409
MILANO_CENTRALE = 830001700


def in_three_days() -> datetime:
    return (datetime.now() + timedelta(days=3)).replace(hour=8, minute=0, second=0)


def check_solutions(solutions: list[object]) -> None:
    assert solutions, "the API returned no train"
    first = solutions[0]
    assert first.departure_time.utcoffset() is not None
    assert first.origin == "Roma Termini"
    assert first.destination == "Milano Centrale"
    assert first.offers or first.min_price_eur is None
    assert first.raw["solution"]["id"] == first.solution_id


def test_sync_round_trip() -> None:
    with TrenitClient() as client:
        stations = client.search_stations("Milano")
        centrale = next(s for s in stations if s.display_name == "Milano Centrale")
        assert centrale.id == MILANO_CENTRALE

        solutions = client.search_solutions(ROMA_TERMINI, centrale.id, in_three_days())
        check_solutions(solutions)
        assert client.last_search_id
        assert client.last_cart_id


async def test_async_round_trip() -> None:
    async with AsyncTrenitClient() as client:
        solutions = await client.search_solutions(
            ROMA_TERMINI, MILANO_CENTRALE, in_three_days(), direct_only=True
        )
        check_solutions(solutions)
        assert all(solution.transfers == 0 for solution in solutions)
