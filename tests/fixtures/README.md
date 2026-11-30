# Test fixtures

Responses from Trenitalia's website BFF, replayed by the unit tests. No test in
the default run talks to the network.

| File | Origin | Request that produced it |
|---|---|---|
| `locations_search.json` | Captured live, 2026-11-26 23:30 UTC | `GET /Channels.Website.BFF.WEB/website/locations/search?name=Milano&limit=10` |
| `ticket_solutions.json` | Captured live, 2026-11-26 23:31 UTC | `POST /Channels.Website.BFF.WEB/website/ticket/solutions`, Roma Termini (830008409) to Milano Centrale (830001700), `departureTime` `2026-11-30T08:00:00.000+01:00`, 1 adult, limit 10 |
| `ticket_solutions_error.json` | Copied from a published bug report (SimoDax/Trenitalia issue 8, June 2024), not captured live | Body the BFF returns inside a 200 OK when it rejects a search |

The two live captures are stored byte for byte as the server sent them. Nothing
was redacted: they contain only timetables, fares and anonymous search
identifiers, and the session cookies that came with the responses were not kept.

What the train search capture contains:

- 8 direct `Frecciarossa` journeys with 10 to 12 offers each across 6 service
  classes (`STANDARD` to `EXECUTIVE`), fares named `BASE` and `Economy`.
- 13 `SOLD_OUT` offers, which carry `availableAmount: 0` and `price: null`.
- 2 multi-leg regional journeys. One has 4 trains, 3 transfers and a single
  offer whose `availableAmount` is the sentinel `32767`.
- 1 journey with `price: null` and no `grids` at all, so no offers.
