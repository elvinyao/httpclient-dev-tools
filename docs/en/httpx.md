# HTTPX backend guide

**English** | [日本語](../ja/httpx.md) | [简体中文](../zh/httpx.md)

The HTTPX backend supports both the synchronous `httpx.Client` and the
asynchronous `httpx.AsyncClient`. It uses the native `Retry` and
`RetryTransport` from `httpx-retries` 0.4.6, does not wrap the response, and
does not turn HTTPX exceptions into Requests or domain exceptions.

Related: [Requests backend](usage.md), [aiohttp backend](aiohttp.md),
[backend comparison](comparison.md).

## 1. Installation and public API

```bash
pip install 'resilient-http-client[httpx]'
# or
uv add 'resilient-http-client[httpx]'
```

The HTTPX API lives in its own submodule:

```python
from resilient_http_client.httpx import (
    Retry,
    create_async_client,
    create_client,
    create_retry,
)
```

- `Retry` is the native `httpx_retries.Retry`, not `urllib3.util.Retry`.
- `create_retry()` builds a conservative policy for common cases.
- `create_client()` returns a native synchronous `httpx.Client`.
- `create_async_client()` returns a native asynchronous `httpx.AsyncClient`.

Do not import Retry from the package root and pass it to the HTTPX factories.
The root `Retry` belongs to urllib3 and is not compatible; the factory raises a
clear `TypeError` before creating any connection pool.

## 2. Recommended usage

### 2.1 Synchronous client

```python
import httpx

from resilient_http_client.httpx import create_client, create_retry


def get_user(client: httpx.Client, user_id: str) -> dict:
    try:
        response = client.get(f"/v1/users/{user_id}")
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        # This is the final HTTPX exception after all internal attempts.
        raise


# Create once at startup; every call reuses the same client and pool. Close on exit.
with create_client(create_retry(), timeout=(3, 20)) as client:
    client.base_url = "https://api.example.com"
    client.headers["User-Agent"] = "my-service/1.0"

    first = get_user(client, "123")
    second = get_user(client, "456")
```

`base_url`, `headers`, `auth` and `event_hooks` are writable attributes of the
native `httpx.Client`. Set them after the factory returns; there is no need to
bypass the factory.

### 2.2 Asynchronous client

```python
import httpx

from resilient_http_client.httpx import create_async_client, create_retry


async def get_user(client: httpx.AsyncClient, user_id: str) -> dict:
    try:
        response = await client.get(f"/v1/users/{user_id}")
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        raise


async def main() -> None:
    # For example, create it once in a FastAPI lifespan, reuse it for every
    # request, and close it when the app shuts down.
    async with create_async_client(create_retry(), timeout=(3, 20)) as client:
        client.base_url = "https://api.example.com"
        first = await get_user(client, "123")
        second = await get_user(client, "456")
```

The synchronous and asynchronous factories take the same Retry. Synchronous
backoff blocks the current thread; asynchronous backoff uses `asyncio.sleep()`
and does not block the event loop.

## 3. `create_retry()`

The helper's full set of common parameters:

```python
retry = create_retry(
    total=3,
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
    status_forcelist=frozenset({429, 500, 502, 503, 504}),
    retry_on_exceptions=(
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
        httpx.ProxyError,
    ),
    backoff_factor=0.5,
    backoff_jitter=1.0,
    max_backoff_wait=60.0,
)
```

The helper also always sets:

```python
respect_retry_after_header = True
```

Parameters:

| Parameter | Default | Meaning |
|---|---:|---|
| `total` | `3` | Total retries allowed after the first attempt |
| `allowed_methods` | `GET/HEAD/OPTIONS` | Methods that may enter the RetryTransport retry loop at all |
| `status_forcelist` | `429/500/502/503/504` | Response statuses that trigger a retry |
| `retry_on_exceptions` | six common transport errors | Transport exceptions that trigger a retry |
| `backoff_factor` | `0.5` | Scale factor of the exponential backoff |
| `backoff_jitter` | `1.0` | Fraction (`0..1`) of each backoff that is randomised; `1.0` is full jitter, `0` turns it off |
| `max_backoff_wait` | `60.0` | Upper bound of a single wait, in seconds, for both exponential backoff and `Retry-After` |

`total=3` means at most 3 retries after the first attempt, so at most 4
sends. Every logical request starts at `attempts_made=0`; retries used by one
request do not affect the next request on the same client.

### 3.1 HTTPX only has a total budget

`httpx_retries.Retry` 0.4.6 only has `total`. It has no urllib3-style
`connect`, `read`, `status` or `other` budgets. Status responses and every
allowed exception share one budget; you cannot say "up to 3 connect retries
but only 1 status retry".

If you need separate budgets, use the Requests or aiohttp backend, or build an
explicit state machine in your business layer. Do not pass a urllib3 Retry to
the HTTPX factories.

### 3.2 `allowed_methods` gates every retry

HTTPX's `RetryTransport` checks the method before entering the retry loop, so
`allowed_methods` limits:

- Status code retries.
- Retries of connection errors such as connect timeout, DNS failure and
  connection refused.
- Retries of read timeouts, dropped connections and every other configured
  transport exception.

With the default policy, a POST is therefore not retried even when it failed
before the connection was made. This differs from Requests and aiohttp, where
urllib3's connect category is not limited by `allowed_methods`.

The helper rejects an empty `allowed_methods`, because httpx-retries 0.4.6
replaces an empty set with its own upstream default set, which can quietly
widen what gets retried. To turn all retries off, use:

```python
retry = create_retry(total=0)
```

### 3.3 Turning status retries off

The helper treats `None` or an empty set as "disable all HTTP status retries":

```python
retry = create_retry(status_forcelist=())
```

Internally the policy stores an impossible status value to keep that intent,
because httpx-retries 0.4.6 would otherwise replace an empty set with its own
default statuses.

### 3.4 Default exception set

Retried by default:

- `httpx.ConnectError`
- `httpx.ConnectTimeout`
- `httpx.ReadError`
- `httpx.ReadTimeout`
- `httpx.RemoteProtocolError`
- `httpx.ProxyError`

Exceptions not in the list are not retried by default, for example
`httpx.WriteError`, `httpx.WriteTimeout`, `httpx.PoolTimeout`, URL errors or
bugs in your own code. HTTPX may wrap a TLS or certificate handshake failure
in `httpx.ConnectError`, which is in the list, so such a failure can still be
retried; judge by the exception type you actually get. Before widening the
set, confirm that the method is idempotent and the body can be replayed:

```python
retry = create_retry(
    retry_on_exceptions=(
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
        httpx.ProxyError,
        httpx.WriteTimeout,
    ),
)
```

Passing `None` or an empty set explicitly disables every transport exception
retry, so httpx-retries does not turn `None` back into its wider upstream
default:

```python
retry = create_retry(retry_on_exceptions=None)
```

This does not turn off status code retries; to turn everything off, set
`total=0`.

## 4. Backoff and `Retry-After`

Ignoring `Retry-After`, httpx-retries 0.4.6 uses:

```text
backoff_factor * 2 ** attempts_made
```

With the default `backoff_factor=0.5`, the first three retries compute
`1s, 2s, 4s`. The helper defaults to `backoff_jitter=1.0` (full jitter), so the
actual wait is a random value between 0 and that number, which keeps many
instances from retrying at the same time. Pass `backoff_jitter=0` for a fixed
sequence. The helper caps every wait at `max_backoff_wait=60s` (the native
Retry default is 120 seconds).

With `respect_retry_after_header=True`, a valid `Retry-After` on a retried
response takes precedence over exponential backoff, and is capped by
`max_backoff_wait` as well. Keep in mind:

- HTTPX only retries when the status is already in `status_forcelist`;
  `Retry-After` alone never makes another status retryable.
- An unparsable header logs a warning and falls back to exponential backoff;
  no policy exception is raised.
- A timeout does not cut a synchronous sleep short; the async client's sleep
  can be cancelled from outside.
- When the upstream sends `Retry-After: 3600`, the client waits only
  `max_backoff_wait` (60 seconds by default) before retrying.

Advanced example:

```python
import httpx

from resilient_http_client.httpx import Retry, create_client


retry = Retry(
    total=5,
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
    status_forcelist=frozenset({429, 500, 502, 503, 504}),
    retry_on_exceptions=(
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.ReadTimeout,
        httpx.RemoteProtocolError,
        httpx.ProxyError,
    ),
    backoff_factor=0.5,
    backoff_jitter=0.25,
    max_backoff_wait=30,
    respect_retry_after_header=True,
)

with create_client(retry, timeout=(3, 20)) as client:
    response = client.get("https://api.example.com/health")
```

In httpx-retries 0.4.6, `backoff_jitter` is a fraction from `0` to `1`. That is
different from urllib3, where it is a number of random seconds added to the
wait.

## 5. Timeouts

The factory signatures:

```python
def create_client(retry, *, timeout, transport=None) -> httpx.Client: ...


def create_async_client(retry, *, timeout, transport=None) -> httpx.AsyncClient: ...
```

`timeout` has no default and must be passed. Leaving it out raises
`TypeError` immediately, so you never switch off HTTPX's native 5-second
default without noticing.

The timeout can be a number, an `httpx.Timeout`, or a 2-, 3- or 4-tuple. The
factory normalises a tuple into the connect/read/write/pool fields of
`httpx.Timeout`; any other length raises `TypeError` at once.

### 5.1 Defaults and overrides

An explicit `timeout=None` switches off HTTPX's native 5-second default, with
no limit for any of the four phases. Only write it when you really want to wait
forever:

```python
with create_client(create_retry(), timeout=None) as client:
    # No timeout for connect/read/write/pool.
    response = client.get(url)
```

In production, configure it explicitly:

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    # 2-tuple: connect=3, read=20, no limit for write/pool.
    normal = client.get(url)

    # Per-request number: 5 seconds for all four phases.
    bounded = client.get(url, timeout=5)

    # Per-request explicit None: no timeout for any phase.
    unbounded = client.get(url, timeout=None)
```

Use the native type to control the four phases separately:

```python
timeout = httpx.Timeout(
    connect=3,
    read=20,
    write=10,
    pool=2,
)

with create_client(create_retry(), timeout=timeout) as client:
    response = client.get(url)
```

### 5.2 A timeout is not a deadline for all retries

HTTPX timeouts limit the connect, read, write and pool operations separately
and apply again on every physical attempt. Attempts, backoff and
`Retry-After` add up; `timeout=20` does not mean the whole logical request ends
within 20 seconds.

If you need an overall SLA, use a synchronous deadline at a higher level, or
wrap async calls in `asyncio.timeout()` (Python 3.11+) or your framework's
cancellation. On Python 3.9/3.10 use `asyncio.wait_for()`. Either way, think
about whether the upstream operation may already have run when you cancel.

## 6. Status responses and native exceptions

httpx-retries 0.4.6 has no urllib3-style `raise_on_status`. When status
retries run out, the last native `httpx.Response` is always returned:

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    response = client.get(url)
    response.raise_for_status()
```

- Statuses not in the list, such as 400 or 403, return at once.
- 429/500/502/503/504 are retried first; the last response is returned when
  the retries run out.
- `response.raise_for_status()` raises `httpx.HTTPStatusError` for a final
  4xx/5xx.
- When transport retries run out, the last native HTTPX exception is raised
  again, for example `httpx.ConnectError` or `httpx.ReadTimeout`.

Your business layer can log once, only when the final result fails:

```python
try:
    with create_client(create_retry(), timeout=(3, 20)) as client:
        response = client.get(url)
        response.raise_for_status()
except httpx.HTTPStatusError as error:
    status = error.response.status_code
    # Map the final status to a domain exception.
    raise
except (httpx.TimeoutException, httpx.NetworkError):
    # All internal transport attempts are finished.
    raise
except httpx.HTTPError:
    raise
```

## 7. Redirects

HTTPX clients default to `follow_redirects=False`, unlike Requests and aiohttp,
which follow redirects automatically:

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    response = client.get(url, follow_redirects=True)
```

Redirects are handled at the HTTPX client level and do not use the Retry
`total` of a physical request. With automatic redirects on, every redirect hop
is a new transport request with a full retry budget, so the total number of
sends can be well above `total + 1`. Earlier responses are in
`response.history`.

## 8. Streaming and body replay

HTTPX uses an explicit stream context:

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    with client.stream("GET", download_url) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            process(chunk)
```

The async version uses `async with client.stream(...)` and `async for`.

`RetryTransport` only sees exceptions raised before the transport returns the
response headers. After that, a timeout, reset or truncation during `.read()`,
`.iter_bytes()` or async body consumption is not retried transparently. The
context manager makes sure the response is closed or the connection returned.

RetryTransport sends the same `httpx.Request` again. Buffered bodies such as
bytes or JSON can usually be replayed; generators, iterators, file streams and
other streaming uploads may already be consumed and cannot be assumed
replayable. Before allowing retries for POST/PUT/PATCH/DELETE, confirm all of:

1. The remote operation is idempotent, or uses a stable idempotency key.
2. Every attempt sends exactly the same body, and it can be read again.
3. Sending again is safe even if the first request ran but its response was
   lost.

## 9. Client and connection pool lifecycle

By default every factory call creates a new client, a `RetryTransport`, an
underlying HTTP transport and a connection pool. Two default factory calls
never share cookies, auth, pools or closed state.

```python
with create_client(create_retry(), timeout=(3, 20)) as client:
    first = client.get(first_url)
    second = client.get(second_url)
```

Requests on the same client share client state and the pool, but every
logical request has its own retry count. A connection may be reused, or opened
again by a later attempt after it broke.

An async client must be closed:

```python
async with create_async_client(create_retry(), timeout=(3, 20)) as client:
    response = await client.get(url)
```

Do not create a new client for every small request. Reuse it within a clear
business call, worker or application lifetime, and follow HTTPX's own rules
about threads, tasks and event loops.

### 9.1 Injecting a native transport

Low-level settings such as proxies, TLS/mTLS, HTTP/2, connection limits, Unix
domain sockets or the local address go into `transport=`. The factory wraps it
in exactly one `RetryTransport`:

```python
import httpx

from resilient_http_client.httpx import create_client, create_retry


transport = httpx.HTTPTransport(
    proxy="http://proxy.example.com:8080",
    verify=True,
    limits=httpx.Limits(max_connections=50),
)

with create_client(
    create_retry(),
    transport=transport,
    timeout=(3, 20),
) as client:
    response = client.get("https://api.example.com/health")
```

The async factory takes an `httpx.AsyncHTTPTransport`. Only unwrapped native
sync/async transports are accepted; the wrong type or a transport that is
already a `RetryTransport` raises `TypeError` at once, to prevent two layers of
retries.

Ownership of the transport moves to the returned client, and closing the
client closes it too. So do not pass the same transport to several factories,
and do not close it yourself while the client is alive.

> **Proxy environment variables:** the factory has to hand a custom
> `RetryTransport` to the HTTPX client, so the client-level automatic mounting
> from `HTTP_PROXY`/`HTTPS_PROXY` does not happen. If you need a proxy, build
> `HTTPTransport(proxy=...)` explicitly as above. This does not switch off
> other `trust_env` behaviour inside HTTPTransport, such as certificate
> environment variables.

The factory does not take client-level arguments such as `base_url`, default
headers/auth/cookies or event hooks, but all of them are writable attributes of
the returned native client, so set them right after creating it:

```python
client = create_client(create_retry(), timeout=(3, 20))
client.base_url = "https://api.example.com"
client.headers["Authorization"] = f"Bearer {token}"
client.event_hooks["response"] = [log_response]
```

## 10. Production checklist

- The `[httpx]` extra is installed, and Retry is imported from
  `resilient_http_client.httpx`.
- A timeout is set explicitly, and everyone knows it is not an overall
  deadline.
- You accept that there is only `total` and no per-category budget.
- You know that `allowed_methods` limits connect and status retries alike.
- The final response is checked with `raise_for_status()` or an explicit
  status check.
- You know the waits that exponential backoff, `Retry-After` and
  `max_backoff_wait` can add.
- Streaming responses are always consumed or closed inside a context manager.
- Retried writes use idempotency keys, and their bodies really can be replayed.
- If you rely on proxy environment variables, you inject a native transport
  with the proxy configured instead.
- Async applications use `create_async_client()` and never run the sync client
  in the event loop.
