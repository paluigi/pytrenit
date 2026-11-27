# Anti-detection

Trenitalia's website sits behind a commercial bot-protection layer. Its own
pages call the same API pytrenit calls, from a real browser. pytrenit aims to
make its requests look like one of those calls.

Nothing here guarantees anything. It lowers the odds of being told apart from
a browser, and the knobs below are there for when Trenitalia tightens things.

## What a request looks like

| Aspect | Default | How to change it |
|---|---|---|
| TLS and HTTP/2 fingerprint | Matches the User-Agent's browser family | `impersonate="chrome136"` |
| User-Agent | One desktop Chrome, Edge or Safari, sampled per client | `headers={"User-Agent": "..."}` |
| Headers | The website's own, plus client hints for Chrome and Edge | `headers={...}` |
| Delay before each request | Random, between 0.10 and 0.90 seconds | `delay_range=(1.0, 3.0)` or `None` |
| Warm-up | Home page fetched before the first search | `auto_warmup=False` |
| Proxy | None | `proxy="http://user:pass@host:8080"` |

## TLS fingerprint

A server can tell a request made with Python's usual HTTP libraries from one
made by a browser, before looking at any header, because they differ in how
they negotiate TLS and HTTP/2. pytrenit sends through
[curl_cffi](https://github.com/lexiforest/curl_cffi), which reproduces a real
browser's negotiation.

The browser it imitates follows from the User-Agent, so the two agree:

| User-Agent | Impersonation profile |
|---|---|
| Chrome, Edge, Opera, Brave, other Chromium browsers | `chrome` |
| Chrome on Android | `chrome_android` |
| Safari on macOS | `safari` |
| Any browser on iPhone or iPad | `safari_ios` |
| Firefox | `firefox` |
| Anything pytrenit does not recognise | `chrome` |

To choose a profile yourself, pass any name the installed curl_cffi supports:

```python
with TrenitClient(impersonate="safari") as client:
    ...
```

An explicit `impersonate` is used as given. Make sure it matches the
User-Agent you send, because pytrenit does not check that for you.

## User-Agent rotation

Every client picks one User-Agent when it is created, and keeps it for its
whole life, as a browser would. The candidates come from
[fake-useragent](https://github.com/fake-useragent/fake-useragent), restricted
to desktop Chrome, Edge and Safari on Windows, macOS and Linux. The catalogue
ships inside the package: nothing is downloaded when a client is created.

To send a User-Agent of your own instead, put it in `headers`. It is sent
exactly as given:

```python
with TrenitClient(
    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ..."}
) as client:
    ...
```

If the catalogue cannot be loaded, pytrenit falls back to a built-in list of
three User-Agents and logs a warning on the `pytrenit.transport` logger.

## Headers

### The defaults

With no headers from you, pytrenit sends what the website sends when its pages
call the API:

```http
Accept: application/json, text/plain, */*
Accept-Language: it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7
Origin: https://www.lefrecce.it
Referer: https://www.lefrecce.it/
Sec-Fetch-Dest: empty
Sec-Fetch-Mode: cors
Sec-Fetch-Site: same-origin
```

curl_cffi's own default headers are switched off. They describe one fixed
browser build on one fixed operating system, which would not match a sampled
User-Agent.

### Client hints

Chrome and Edge add three headers of their own to every request:
`sec-ch-ua`, `sec-ch-ua-mobile` and `sec-ch-ua-platform`. pytrenit derives them
from the User-Agent, so that they agree with it:

```http
sec-ch-ua: "Google Chrome";v="134", "Chromium";v="134", "Not?A_Brand";v="99"
sec-ch-ua-mobile: ?0
sec-ch-ua-platform: "macOS"
User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ... Chrome/134.0.0.0 ...
```

The brand, the major version and the platform are exact. The third, garbled
brand entry is not: Chromium changes it from one version to the next, and
pytrenit always sends `"Not?A_Brand";v="99"`.

Safari and Firefox send no client hints, so neither does a client with one of
their User-Agents.

### Your own headers

Headers you pass win over the defaults, compared without regard to case:

```python
with TrenitClient(headers={"Accept-Language": "de-DE,de;q=0.9"}) as client:
    ...
```

A value of `None` removes the header altogether:

```python
with TrenitClient(headers={"Accept-Language": None}) as client:
    ...
```

The order of the headers is fixed and modelled on Chrome's. Real browsers vary
it with the kind of request.

## Delay between requests

Before every request, including the warm-up, a client sleeps for a random
time. The default is between 0.10 and 0.90 seconds, rounded to 0.01, so that
requests do not arrive in bursts.

```python
# Send requests without waiting, for tests.
TrenitClient(delay_range=None)

# Wait between 2 and 5 seconds, for sustained polling.
TrenitClient(delay_range=(2.0, 5.0))
```

Trenitalia's own pages wait for a user to click, so a longer delay is the
more realistic choice. Turn the delay off only in tests.

## Warm-up

Trenitalia's website sets its anti-bot cookies when a page is first opened.
By default a client opens the home page once, right before its first search,
so that its API calls carry those cookies from the start.

```python
with TrenitClient() as client:
    # The next line fetches the home page first, then searches.
    trains = client.search_solutions(830008409, 830001700, departure)
```

It happens at most once per client, and it counts as done even if the home
page is refused: the search goes ahead either way. If the home page cannot be
reached at all, the next search tries again.

To warm up ahead of time, or with `auto_warmup=False`, call `warmup()`. It
returns `True` when the home page answered with a success status.

## Proxies

A proxy is given as a URL. It is used for every request the client makes.

```python
# HTTP proxy with a password.
TrenitClient(proxy="http://user:pass@proxy.example.com:8080")

# SOCKS5 proxy.
TrenitClient(proxy="socks5://proxy.example.com:1080")

# A different proxy for HTTPS, which is what the API uses.
TrenitClient(proxy={"https": "http://proxy.example.com:8080"})
```

A mapping may use the keys `http`, `https` and `all`. Quote a username or
password that contains special characters:

```python
from urllib.parse import quote

TrenitClient(proxy=f"http://user:{quote('p@ss:word', safe='')}@proxy.example.com:8080")
```

When `proxy` is not set, the usual `HTTPS_PROXY`-style environment variables
still apply, because the library underneath reads them.

### Rotating proxies

Make one client per proxy address. A client's cookies, TLS session and
User-Agent belong together, and to the address they were created from. A new
client picks a new User-Agent and warms itself up, which costs one request.

## Reuse clients

Each new client is a new identity: a new User-Agent and a new session. Prefer
one client for a run of related requests over a client per request.

## When requests are refused

`WafBlockedError`
: The firewall answered with a 403 or a challenge page instead of data.

    - Slow down with a larger `delay_range`.
    - Try a residential or mobile proxy. Addresses that belong to hosting
      providers are, as a rule of thumb with bot-protection systems, treated
      with more suspicion.
    - Reuse one client, so that its cookies carry over between requests.
    - Update `curl-cffi`. Its browser fingerprints follow real browser
      releases, and an old fingerprint stands out.

`RateLimitError`
: Trenitalia throttled the request. `retry_after` holds the wait it advises,
    in seconds, when it sent one.

`TrenitHttpError` with some other status
: The API changed or is failing. `response_text` holds the body.

## What pytrenit does not do

A real browser also runs the bot-protection layer's JavaScript. pytrenit does
not, and cannot. Whether that matters is for Trenitalia's side to decide, and
it can change without notice.
