# aiohttp backend guide

**English** | [日本語](../ja/aiohttp.md) | [简体中文](../zh/aiohttp.md)

The aiohttp backend returns a native `aiohttp.ClientSession` and runs async
retries through aiohttp's client middleware (aiohttp 3.12 or newer). The policy
is the same `urllib3.util.Retry` as the package root, so the common parameters
and per-category budgets match the Requests backend; actual I/O, responses,
exceptions and redirects keep aiohttp's native behaviour.

Related: [Requests backend](usage.md), [HTTPX backend](httpx.md),
[backend comparison](comparison.md).

## 1. Installation and public API

```bash
pip install 'resilient-http-client[aiohttp]'
# or
uv add 'resilient-http-client[aiohttp]'
```

```python
from resilient_http_client.aiohttp import Retry, create_retry, create_session
```

- `Retry` is `urllib3.util.Retry`.
- `create_retry()` is the same function as the Requests helper in the root
  package.
- `create_session()` returns a native `aiohttp.ClientSession`, not a custom
  subclass.

The public API is deliberately small. The middleware is an implementation
detail and should not be imported by applications.

## 2. Recommended usage

A `ClientSession` must be created inside a running event loop and closed with
`async with`:

```python
import aiohttp

from resilient_http_client.aiohttp import create_retry, create_session


async def get_user(session: aiohttp.ClientSession, user_id: str) -> dict:
    try:
        async with session.get(f"v1/users/{user_id}") as response:
            response.raise_for_status()
            return await response.json()
    except aiohttp.ClientError:
        # This is the final aiohttp exception after the internal retries.
        raise


async def main() -> None:
    # Create once at startup; every call reuses the same session and pool. Close on exit.
    async with create_session(
        create_retry(),
        timeout=(3, 20),
        base_url="https://api.example.com/",
        headers={"User-Agent": "my-service/1.0"},
    ) as session:
        first = await get_user(session, "123")
        second = await get_user(session, "456")
```

Apart from `timeout` and `middlewares`, `create_session()` passes every other
keyword argument to `aiohttp.ClientSession` unchanged, for example
`base_url`, `headers`, `connector`, `trust_env` and `trace_configs`.
`middlewares` is rejected because it would replace the retry middleware.

Backoff uses `asyncio.sleep()` and does not block the event loop. Cancelling
the current task interrupts the wait as usual; the middleware never swallows
the cancellation.

## 3. Retry policy

aiohttp reuses the Requests backend's helper:

```python
retry = create_retry(
    total=3,
    connect=None,
    read=None,
    status=None,
    other=0,
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
    status_forcelist=frozenset({429, 500, 502, 503, 504}),
    backoff_factor=0.5,
    backoff_max=30.0,
    backoff_jitter=0.5,
    retry_after_max=60,
    raise_on_status=False,
)
```

The helper also always sets:

```python
redirect = 0
respect_retry_after_header = True
```

| Parameter | Default | Meaning |
|---|---:|---|
| `total` | `3` | Shared retry cap over all categories |
| `connect` | `None` | Cap for connection-phase errors |
| `read` | `None` | Cap for errors after the connection was made and before the response headers |
| `status` | `None` | Cap for retryable status responses |
| `other` | `0` | Cap for other errors; not retried by default |
| `allowed_methods` | `GET/HEAD/OPTIONS` | Methods allowed for read and status retries |
| `status_forcelist` | `429/500/502/503/504` | Status codes that force a retry |
| `backoff_factor` | `0.5` | urllib3 exponential backoff factor |
| `backoff_max` | `30.0` | Upper bound of a single exponential backoff wait, in seconds |
| `backoff_jitter` | `0.5` | Adds a random 0 to this many seconds to every non-zero backoff; `0` turns it off |
| `retry_after_max` | `60` | Upper bound of a single `Retry-After` wait, in seconds |
| `raise_on_status` | `False` | Return the last response when status retries run out |

`connect/read/status=None` means no separate cap for that category, not
unlimited retries; they are all still bounded by `total=3`. `total=3` means at
most 3 retries after the first attempt, so at most 4 sends.

Each logical request builds its own immutable Retry/history state from the
original policy. Retries used by one request on a session never affect the
next request, and the `retry.history` you passed in is never changed.

### 3.1 How aiohttp exceptions map to urllib3 categories

The middleware only uses the mapped exception to calculate the budget; the
application still receives the original aiohttp exception.

| aiohttp failure | Retry category | Retried by default | Limited by `allowed_methods` |
|---|---|---:|---:|
| `ConnectionTimeoutError`, ordinary `ClientConnectorError` (DNS, connection refused, ...) | connect | Yes | No |
| `ClientConnectionError` after the connection was made (disconnects, some protocol/read errors) | read | Yes | Yes |
| TLS, certificate and fingerprint errors | other | No, `other=0` | N/A |
| `ClientPayloadError` | other | No, `other=0` | N/A |
| Any other `ClientError` | other | No, `other=0` | N/A |

A connection failure is treated as happening before the request was sent, so
even a POST can be retried within the `connect` budget. The HTTPX backend is
different: its method gate blocks connect retries for POST.

A read failure may happen after the server already executed the request. By
default POST gets no read or status retries; only add write methods when the
remote operation is idempotent and the body can be replayed.

> **urllib3 semantics:** `allowed_methods=None` and an empty set both mean
> "allow every method", not "turn method retries off". To turn all retries
> off, set `total=0`; to turn off one kind, set the matching category budget or
> status set.

### 3.2 aiohttp's own extra connection retry

aiohttp transparently retries some idempotent requests once on a persistent
connection. If that retry wrapped the middleware, it could start the whole
Retry policy over again. The factory turns this extra retry off so that
`total` and the category budgets stay exact; the number of retries the
application sees is decided only by the policy you passed.

## 4. Status responses, backoff and `Retry-After`

Default status behaviour:

- `429/500/502/503/504` are retried when the method allows it.
- Ordinary 400/401/403/404 and 5xx codes not in the set return at once.
- With `raise_on_status=False`, the final native `aiohttp.ClientResponse` is
  returned when the status budget runs out.
- When the application calls `response.raise_for_status()`, a final 4xx/5xx
  raises `aiohttp.ClientResponseError`.

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(url) as response:
        response.raise_for_status()
        payload = await response.json()
```

If the Retry was created with `raise_on_status=True`, the middleware calls
aiohttp's `response.raise_for_status()` itself when retryable statuses run
out, so the error is still `aiohttp.ClientResponseError` and urllib3's
`MaxRetryError` never reaches the application. This option does not make an
ordinary, non-retryable 400 raise automatically; callers should still check
the final status in one place.

### 4.1 Exponential backoff

aiohttp uses urllib3 to calculate the wait and then waits asynchronously with
`asyncio.sleep()`. With the default `backoff_factor=0.5`, `backoff_jitter=0.5`
and three consecutive retries, the sleeps are about `0s, 1-1.5s, 2-2.5s`;
pass `backoff_jitter=0` for a fixed `0s, 1s, 2s`. `backoff_max`,
`backoff_jitter` and `retry_after_max` can all be passed to `create_retry()`.

### 4.2 `Retry-After`

With `respect_retry_after_header=True`, the middleware prefers the wait parsed
by urllib3:

- Following urllib3's rules, `Retry-After` can make `413`, `429` and `503`
  retryable even when the status is not in `status_forcelist`.
- The method must still be allowed by `allowed_methods`.
- The wait is not limited by the connect/read timeout. With a native
  `ClientTimeout(total=...)`, aiohttp's total timeout covers the whole logical
  request and can interrupt the wait.
- The helper defaults to `retry_after_max=60`: larger values are cut to 60
  seconds without raising. A native Retry created directly uses urllib3's cap
  of 21600 seconds (6 hours), so set it yourself.
- An unparsable header (for example `"1.5"`) is treated as if there were no
  `Retry-After`, and exponential backoff is used instead; urllib3's
  `InvalidHeader` never reaches the caller. In the same situation the Requests
  backend raises `requests.exceptions.InvalidHeader`.

## 5. Timeout mapping

The factory accepts the common Requests-style values:

```python
def create_session(retry, *, timeout, **session_kwargs) -> aiohttp.ClientSession: ...
```

`timeout` has no default and must be passed; leaving it out raises
`TypeError` immediately.

### 5.1 Factory argument

| Factory `timeout` | Resulting `aiohttp.ClientTimeout` |
|---|---|
| `None` | `total/connect/sock_connect/sock_read` are all `None` |
| `5` | `connect=5`, `sock_connect=5`, `sock_read=5`, `total=None` |
| `(3, 20)` | `connect=3`, `sock_connect=3`, `sock_read=20`, `total=None` |
| `(None, 20)` | Only the socket read is limited |
| `(3, None)` | Only the connection phase is limited |
| `aiohttp.ClientTimeout(...)` | Kept as is; every native field is supported |

An explicit `timeout=None` overrides aiohttp's native defaults (5 minutes
total, 30 seconds socket connect) and sets no timeout at all. Only write it
when you really want to wait forever; in production pass real values.

In a Requests-style number or tuple, every non-`None` value must be a finite
number greater than 0. Booleans, 0, negative numbers, NaN and infinity are
rejected before the session is created, so aiohttp never reads 0 or a negative
number as "no timeout for this phase". If you want aiohttp's advanced
semantics in full, pass a native `aiohttp.ClientTimeout`, which the factory
keeps unchanged.

`connect` covers both waiting for a pooled connection and opening a new one;
the factory writes the same value into `sock_connect`. `sock_read` is the
longest wait between two socket reads, not the time for a whole download.
These connect/read limits apply to each physical retry attempt; they do not
combine attempts and backoff into one timer.

### 5.2 Per-request overrides use aiohttp's native rules

The `(connect, read)` tuple is only for creating the session. A per-request
`timeout=` is parsed by aiohttp's own API, so you cannot pass that tuple there:

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    # Omitted: use the session's connect/read settings.
    normal = await session.get(url)

    # A per-request number is a cumulative total timeout covering the whole
    # middleware retry loop, not 5 seconds each for connect and read.
    bounded = await session.get(url, timeout=5)

    # Use ClientTimeout for fine-grained overrides.
    custom = await session.get(
        url,
        timeout=aiohttp.ClientTimeout(
            total=30,
            connect=2,
            sock_connect=2,
            sock_read=10,
        ),
    )

    # Per-request explicit None turns the timeout off for that request.
    unbounded = await session.get(url, timeout=None)

    normal.release()
    bounded.release()
    custom.release()
    unbounded.release()
```

In normal code, prefer `async with` for each response; the explicit
`release()` calls above only keep the override examples together.

### 5.3 aiohttp can set a real total timeout

The factory's number and 2-tuple forms deliberately set `total=None` so they
behave like Requests' connect/read. To limit a whole logical request, pass the
native object:

```python
timeout = aiohttp.ClientTimeout(
    total=30,
    connect=3,
    sock_connect=3,
    sock_read=10,
)

async with create_session(create_retry(), timeout=timeout) as session:
    async with session.get(url) as response:
        response.raise_for_status()
```

aiohttp's `total` is a cumulative limit for the whole high-level request,
covering retry attempts, middleware backoff, redirects and reading the body.
The Requests and HTTPX factories have no equivalent.

## 6. Redirects

aiohttp's GET and ordinary requests default to `allow_redirects=True`; HEAD
defaults to `allow_redirects=False`. The default redirect limit is
`max_redirects=10`:

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(
        url,
        allow_redirects=False,
    ) as response:
        ...
```

`redirect=0` in `create_retry()` only turns off urllib3 Retry's own redirect
counting; aiohttp still handles redirects. Every redirect hop is a new aiohttp
request with a full retry budget, so automatic redirects can push the total
number of sends above `total + 1`. Earlier responses are in
`response.history`. A native `ClientTimeout.total` covers the whole redirect
chain.

## 7. Response body, streaming and replay

aiohttp responses provide the body as a stream by default. You must read,
release or close every response:

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(download_url) as response:
        response.raise_for_status()
        async for chunk in response.content.iter_chunked(64 * 1024):
            await process(chunk)
```

The middleware hands the response to the application as soon as the headers
arrive. A read timeout, reset or truncation during `response.read()`,
`response.json()` or iteration over `response.content` is not retried
transparently. The context manager releases or closes the connection.

When a status retry happens, the middleware first releases the hidden
response so it does not hold a pooled connection.

The middleware calls the same aiohttp request again. Stable, buffered bodies
such as bytes can be replayed; async generators, file streams and other
streaming uploads may already be consumed. Before enabling retries for POST,
PUT, PATCH or DELETE, confirm the operation is idempotent, use a stable
idempotency key, and make sure the body can be read again.

## 8. Native exceptions and domain mapping

When transport retries run out, the middleware raises the last original
aiohttp exception again, not the urllib3 mapping. Common types:

- `aiohttp.ConnectionTimeoutError`
- `aiohttp.ClientConnectorError`
- `aiohttp.ServerDisconnectedError`
- `aiohttp.SocketTimeoutError`
- `aiohttp.ClientSSLError`
- `aiohttp.ClientPayloadError`

URL, redirect and HTTP status errors also stay native aiohttp exceptions, such
as `aiohttp.InvalidURL`, `aiohttp.TooManyRedirects` and
`aiohttp.ClientResponseError`.

```python
try:
    async with create_session(create_retry(), timeout=(3, 20)) as session:
        async with session.get(url) as response:
            response.raise_for_status()
            result = await response.json()
except aiohttp.ClientResponseError as error:
    status = error.status
    # Log by the final HTTP status and map to a domain exception.
    raise
except (aiohttp.ServerTimeoutError, aiohttp.ClientConnectionError):
    # Transport retries are finished.
    raise
except aiohttp.ClientError:
    raise
```

An unparsable `Retry-After` falls back to exponential backoff and raises no
urllib3 exception, so `except aiohttp.ClientError` covers every failure of the
retry layer.

## 9. Session and connection pool lifecycle

Every `create_session()` call creates its own native ClientSession, connector
and connection pool (or uses the `connector` you pass). Separate calls share no
cookies, connections, closed state or retry history.

Reuse the session for a group of related requests:

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(first_url) as first:
        first.raise_for_status()
        first_data = await first.json()

    async with session.get(second_url) as second:
        second.raise_for_status()
        second_data = await second.json()
```

A session shares its pool, but a retry is not guaranteed to use the same TCP
connection; a broken connection can be dropped and opened again.

A ClientSession is bound to the event loop that created it; do not pass it
across event loops, threads or processes. Forgetting
`await session.close()` produces resource warnings and leaks connections;
prefer `async with`.

ClientSession constructor arguments such as `base_url`, default headers, auth,
a custom connector (connection limits, DNS cache, TLS), `trust_env` and
`trace_configs` go straight to `create_session()` as keyword arguments, which
passes them to `aiohttp.ClientSession` unchanged:

```python
connector = aiohttp.TCPConnector(limit=50, ttl_dns_cache=300)
async with create_session(
    create_retry(),
    timeout=(3, 20),
    connector=connector,
    trust_env=True,
) as session:
    ...
```

Only `middlewares` is rejected, because it would replace the retry
middleware.

A per-request `middlewares=` **replaces** the session's middleware; it does
not add to it. Passing an empty tuple bypasses retries on purpose:

```python
async with create_session(create_retry(), timeout=(3, 20)) as session:
    async with session.get(url, middlewares=()) as response:
        # This request uses plain aiohttp behaviour without this project's retries.
        ...
```

A list that only contains your own middleware removes the retries too. Since
this project's retry middleware is private, normal calls should leave this
argument out; if you need your own middleware combination, design the order
and retry boundaries explicitly at a higher level.

## 10. Production checklist

- The `[aiohttp]` extra is installed, and the session is created inside a
  running event loop.
- A timeout is set explicitly; use `ClientTimeout(total=...)` when you need a
  strict overall SLA.
- `total`, `connect`, `read`, `status` and `other` fit the call chain's
  budget.
- You know that connect retries are not limited by `allowed_methods`.
- The final response is checked with `raise_for_status()` or an explicit
  `response.status` check.
- You know the waits that backoff, `Retry-After` and `retry_after_max` can add.
- Every response is read, released or closed.
- Retried writes use a stable idempotency key, and the body really can be
  replayed.
- The session is never used across event loops and is always closed on exit.
