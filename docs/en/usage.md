# Usage guide

**English** | [日本語](../ja/usage.md) | [简体中文](../zh/usage.md)

This guide is for developers using `create_retry()` and `create_session()`. To
write a client class for a REST API, see the [API client guide](api-client.md).
This guide covers configuration in version 0.6.0, the actual retry semantics,
timeouts, error handling and production concerns.

## 1. What this library does

This guide covers the thin factory layer between Requests and urllib3's `Retry`,
which consists of three names:

```python
from resilient_http_client import Retry, create_retry, create_session
```

- `Retry`: the native `urllib3.util.Retry`, for advanced configuration.
- `create_retry()`: builds a conservative Retry policy from a few common
  parameters.
- `create_session()`: creates a new `requests.Session`, mounts the Retry for
  HTTP and HTTPS, and configures the session's default timeout (`timeout` is a
  required keyword-only argument).

This layer does not handle base URLs, domain exceptions, logging, rate limiting,
overall deadlines, or different retry counts per status code. `BaseApiClient`
provides base URLs, exceptions and logging; the rest belongs in separate
components. The library targets synchronous Requests workloads; see the FAQ if
you need to call it from an asyncio application.

## 2. Installation

Install from PyPI:

```bash
pip install resilient-http-client
# or
uv add resilient-http-client
```

To use a version that is not on PyPI yet, install from GitHub and pin a tag or
commit:

```bash
uv add 'resilient-http-client @ git+https://github.com/elvinyao/httpclient-dev-tools@<tag-or-commit>'
```

When developing against a local checkout, add it as an editable path from your
application:

```bash
uv add --editable /path/to/httpclient-dev-tools
```

Python 3.9 or newer is supported.

## 3. Recommended minimal usage

```python
import requests

from resilient_http_client import create_retry, create_session


retry = create_retry()

try:
    with create_session(retry, timeout=(3, 20)) as session:
        response = session.get("https://api.example.com/v1/users/123")
        response.raise_for_status()
        user = response.json()
except requests.RequestException as error:
    # Log, alert, degrade, or map to a domain error.
    raise
```

Four things happen here:

1. `create_retry()` allows at most 3 retries by default. Ignoring redirects, a
   single HTTP request is sent at most 4 times.
2. `(3, 20)` is the connect timeout and the read timeout of each physical
   attempt.
3. When status retries run out, the last response is returned by default. A
   4xx/5xx only raises `HTTPError` when the application calls
   `response.raise_for_status()`.
4. Leaving the `with` block closes the session and its connection pool.

Both `retry` and `timeout` are required arguments of `create_session()`. The
library never hides a default retry policy or an unbounded timeout from the
caller.

## 4. `create_retry()` parameters

The full helper call looks like this:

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

Parameters:

| Parameter | Default | Meaning |
|---|---:|---|
| `total` | `3` | Total retries allowed after the first attempt; the shared cap over all categories |
| `connect` | `None` | Cap for connection-phase errors such as DNS failure, connection refused, connect timeout |
| `read` | `None` | Cap for read/protocol errors after the request was sent and before the full response headers arrived |
| `status` | `None` | Cap for retryable HTTP status responses |
| `other` | `0` | Cap for errors outside the categories above; stops immediately by default to avoid surprising retries |
| `allowed_methods` | `GET/HEAD/OPTIONS` | HTTP methods that may be retried on status and read errors |
| `status_forcelist` | `429/500/502/503/504` | Status codes that trigger a retry when the method allows it |
| `backoff_factor` | `0.5` | Scale factor of the exponential backoff |
| `backoff_max` | `30.0` | Upper bound of a single exponential backoff wait, in seconds |
| `backoff_jitter` | `0.5` | Adds a random 0 to this many seconds to every non-zero backoff; `0` disables jitter |
| `retry_after_max` | `60` | Upper bound of a single `Retry-After` wait, in seconds; larger values are cut to this |
| `raise_on_status` | `False` | Return the final response when status retries run out, instead of raising `RetryError` |

`connect=None`, `read=None` and `status=None` mean "no separate cap for this
category", not unlimited retries. All of them are still bounded by `total=3`.

Every `create_retry()` call returns an independent native Retry object. Retry
is updated immutably at run time: urllib3 creates a new object with its own
history for each logical request, so retries used by one request never count
against the next.

### 4.1 How retries are counted

`total` counts retries and does not include the first attempt:

| `total` | Max retries | Max sends per redirect hop |
|---:|---:|---:|
| `0` | 0 | 1 |
| `1` | 1 | 2 |
| `3` | 3 | 4 |

These counts exclude new requests created by Requests' automatic redirects.
Every redirect hop can run its own retries, so a high-level `session.get()`
that follows several redirects may send more requests than the table shows.

Category caps and `total` apply together, and whichever runs out first stops
the retries. For example:

```python
retry = create_retry(
    total=5,
    connect=3,
    read=1,
    status=2,
)
```

- A run of connection errors is retried at most 3 times.
- A run of read errors is retried at most once.
- A run of retryable status responses is retried at most twice.
- Mixed failures are retried at most 5 times in total.

urllib3 Retry cannot express "retry 500 twice and 429 five times". If you
really need that, build an explicit state machine at a higher level and be
careful about duplicate requests and the overall deadline.

### 4.2 Which failures are retried by default

| Failure or result | Retried by default | Limited by `allowed_methods` |
|---|---:|---:|
| DNS failure, connection refused, connect timeout | Yes, within `connect`/`total` | No |
| Proxy connection failure | Yes, within the matching connection category and `total` | No |
| Read timeout, connection reset or early close before response headers | Yes, within `read`/`total` | Yes |
| `429/500/502/503/504` responses | Yes, within `status`/`total` | Yes |
| Other ordinary 4xx such as `400/401/403/404` | No | N/A |
| 5xx codes not in the list, such as `501/505` | No | N/A |
| TLS/SSL and other "other" errors | No by default, because `other=0` | N/A |
| Timeout, reset or truncation after the headers arrived, while reading the body | No | N/A |

A connection failure happens before the request reached the server, so it is
not limited by `allowed_methods`. With the default policy a POST can still be
retried after a connection-phase failure; POST status responses and read
failures are not retried by default.

A read failure may happen after the server already received and executed the
request. Only add write methods to `allowed_methods` when the remote operation
is idempotent and the request body can be sent again.

> **Note:** `create_retry()` normalizes method names in `allowed_methods` to
> uppercase, rejects a single string or byte sequence (`str`, `bytes`,
> `bytearray`) with `TypeError`, and rejects an empty collection (such as
> `set()` or `()`) with `ValueError`. Pass `allowed_methods=None` if you
> explicitly want to allow every HTTP method, omit the argument to use the
> default (`GET`, `HEAD`, `OPTIONS`), or set `read`, `status`,
> `status_forcelist` or `total` to disable a category of retries.
>
> When constructing a raw `urllib3.util.Retry(...)` directly, be careful:
> urllib3 treats both `allowed_methods=None` and any empty collection as
> "allow every HTTP method", and does not upper-case entries for you.

### 4.3 Exponential backoff

urllib3 always uses base 2; `backoff_factor` is a scale factor, not the
exponent. Ignoring `Retry-After` and jitter, the wait after consecutive errors
is roughly:

```text
backoff_factor * 2 ** (consecutive_errors - 1)
```

The first retry usually does not wait. With the default `backoff_factor=0.5`
and three consecutive retries, the sleeps are about `0s, 1-1.5s, 2-2.5s`: the
helper's default `backoff_jitter=0.5` adds a random 0 to 0.5 seconds to every
non-zero backoff so that many instances do not retry at the same moment. Pass
`backoff_jitter=0` for a fixed `0s, 1s, 2s`. The real duration also includes
DNS, connecting, sending, reading and the server's response time.

### 4.4 `Retry-After`

`create_retry()` always sets `respect_retry_after_header=True`. For responses
it applies to, urllib3 waits for the server's `Retry-After` instead of the
normal exponential backoff.

Keep in mind:

- `413`, `429` and `503` with a valid `Retry-After` can trigger a retry, so a
  413 with that header may be retried even though the default
  `status_forcelist` does not contain 413.
- The `Retry-After` wait is not limited by the connect/read timeout.
- The helper defaults to `retry_after_max=60`: when the upstream sends
  `Retry-After: 3600`, the client waits 60 seconds and retries, without
  raising. A native urllib3 Retry caps it at 21600 seconds (6 hours), so set
  it yourself when you create Retry directly. The retry after a cut wait may
  get another 429, which is then handled by the normal status rules; when the
  retries run out the last response is returned.
- An unparsable `Retry-After` is not ignored: Requests raises its native
  `requests.exceptions.InvalidHeader`.

If even 60 seconds is too long, pass a smaller `retry_after_max`, or create a
native Retry with `respect_retry_after_header` turned off. If you need strict
control over the total time of one business call, you must also add an overall
deadline at a higher level.

## 5. Common Retry configurations

### 5.1 Fewer retries and shorter backoff

```python
retry = create_retry(
    total=2,
    status=2,
    backoff_factor=0.2,
)
```

### 5.2 Turn retries off but keep the session factory

```python
retry = create_retry(total=0)

with create_session(retry, timeout=(3, 20)) as session:
    response = session.get(url)
```

### 5.3 Allow status retries for POST with an idempotency key

Only do this when the server explicitly supports idempotency keys and the body
can be sent again:

```python
retry = create_retry(
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS", "POST"}),
)

with create_session(retry, timeout=(3, 20)) as session:
    response = session.post(
        "https://api.example.com/v1/payments",
        headers={"Idempotency-Key": operation_id},
        json={"amount": 1000, "currency": "JPY"},
    )
    response.raise_for_status()
```

The idempotency key must stay the same for every attempt of the same logical
operation. Do not generate a new key on retry.

### 5.4 Advanced native Retry parameters

The helper deliberately covers only the common parameters. For anything it
does not expose, use the exported native Retry directly:

```python
from resilient_http_client import Retry, create_session


retry = Retry(
    total=5,
    connect=5,
    read=2,
    redirect=0,
    status=3,
    other=0,
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
    status_forcelist=frozenset({429, 500, 502, 503, 504}),
    backoff_factor=0.5,
    backoff_max=10.0,
    backoff_jitter=0.25,
    respect_retry_after_header=True,
    retry_after_max=30,
    raise_on_status=False,
)

with create_session(retry, timeout=(3, 20)) as session:
    response = session.get(url)
```

`create_session()` never wraps or changes the Retry you pass.

## 6. `create_session()` and the session lifecycle

The signature, written in a Python 3.9 compatible way:

```python
def create_session(
    retry: Retry,
    *,
    timeout: Optional[Union[float, tuple[Optional[float], Optional[float]]]],
) -> requests.Session: ...
```

`timeout` has no default and must be passed. Leaving it out raises
`TypeError` immediately instead of silently creating a session that may wait
forever. Write `timeout=None` when you really want no timeout. Both `retry`
and `timeout` are validated immediately at factory time (see Section 7.2).

Every call creates:

- A brand-new session.
- Two brand-new HTTPAdapters, one for `http://` and one for `https://`.
- Brand-new connection pools managed by those adapters.

Separate `create_session()` calls never share cookies, headers, auth, hooks,
adapters or connection pools. Closing the first session does not affect the
second:

```python
first = create_session(retry, timeout=(3, 20))
second = create_session(retry, timeout=(3, 20))

assert first is not second

first.close()
try:
    response = second.get(url)
finally:
    second.close()
```

Use `with` to manage the lifecycle:

```python
with create_session(retry, timeout=(3, 20)) as session:
    first = session.get("https://api.example.com/v1/first")
    first.raise_for_status()

    second = session.get("https://api.example.com/v1/second")
    second.raise_for_status()
```

Requests in the same `with` block intentionally share session state and the
connection pool, and may reuse idle TCP connections to the same origin. A
session does not mean one fixed TCP connection; after a connection breaks, a
retry can drop it and open a new one.

Do not share one session between threads without control, and do not pickle
it to another process. Usually each worker or clearly scoped business call
should create and close its own session.

## 7. Timeout configuration and what it really means

### 7.1 Session default and per-request override

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    # No timeout: use the session default (3, 20).
    normal = session.get("https://api.example.com/normal")

    # Explicit value: overrides this request only.
    fast = session.get(
        "https://api.example.com/fast",
        timeout=(1, 5),
    )

    # Explicit None: disables the timeout for this request only.
    unbounded = session.get(
        "https://api.example.com/long-running",
        timeout=None,
    )
```

Half-`None` tuples limit only one phase: `(3, None)` sets a 3-second connect
timeout with no read timeout, and `(None, 20)` sets no connect timeout with a
20-second read timeout:

```python
with create_session(create_retry(), timeout=(3, None)) as session:
    response = session.get("https://api.example.com/slow-stream")

with create_session(create_retry(), timeout=(None, 20)) as session:
    response = session.get("https://api.example.com/slow-connect")
```

Summary:

| Session created with | Per-request call | Result |
|---|---|---|
| `create_session(retry)` | — | `TypeError`: the factory's `timeout` is required |
| `create_session(retry, timeout=None)` | `timeout` omitted | Requests sets no connect/read timeout and may wait forever |
| `create_session(retry, timeout=(3, 20))` | `timeout` omitted | Uses `(3, 20)` |
| `create_session(retry, timeout=(3, None))` | `timeout` omitted | 3 seconds connect, no read timeout |
| `create_session(retry, timeout=(None, 20))` | `timeout` omitted | No connect timeout, 20 seconds read |
| `create_session(retry, timeout=(3, 20))` | `timeout=5` | 5 seconds for both connect and read on this request |
| same | `timeout=(1, 10)` | 1 second connect, 10 seconds read on this request |
| same | `timeout=(None, 20)` | No connect timeout, 20 seconds read on this request |
| same | `timeout=None` | No timeout on this request |

`session.send(prepared_request, ...)` follows the same omit, override and
explicit `None` rules.

`timeout=None` is usually a bad idea in production. It only suits the rare
operation that deliberately sets no Requests connect/read timeout and accepts
waiting forever, not ordinary API calls.

### 7.2 Factory-time validation

`create_session()` validates both `retry` and `timeout` immediately when the
session is created, so misconfigurations fail fast instead of waiting for the
first request:

- `retry` must be an `urllib3.util.Retry` instance; passing anything else
  raises `TypeError`.
- `timeout` must be `None`, a finite positive `int`/`float`, or a 2-tuple
  `(connect, read)` where each item is `None` or a finite positive
  `int`/`float`.
- Raises `TypeError` if `timeout` is omitted, is a `bool`, has an unsupported
  type (such as a string or `urllib3.util.Timeout`), or is a tuple whose
  length is not 2.
- Raises `ValueError` if a numeric timeout (or tuple item) is `<= 0`, `NaN`,
  or `inf` / `-inf` (or an integer too large to convert to `float`).

Per-request `timeout=...` overrides passed directly to `session.get()`,
`session.request()` or `session.send()` are forwarded straight to Requests
without extra factory validation.

### 7.3 A timeout is not an overall deadline

- A number applies to both connect and read.
- A tuple is `(connect_timeout, read_timeout)`, where either item may be `None`.
- Timeouts apply to each physical retry attempt separately.
- The read timeout limits how long the socket waits for data while reading,
  not the time to download the whole body.
- Backoff sleeps, `Retry-After` and multiple attempts do not share one timer.

So:

```python
retry = create_retry(total=3, backoff_factor=0.5)
```

with `timeout=(3, 20)` does not mean the call finishes within 23 seconds. Up to
4 sends, each with its own connect/read waits, plus backoff and
`Retry-After`, can add up to far more than 23 seconds.

If a call must finish within a fixed SLA, add an overall deadline in your
business layer and make sure nothing keeps retrying after it was cancelled or
timed out.

## 8. HTTP status and error handling

The library keeps Requests' native response and exceptions and defines no
domain exceptions.

### 8.1 Recommended flow with `raise_on_status=False`

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    response = session.get(url)
    response.raise_for_status()
```

- A non-retryable status such as 400 or 403 returns the response at once.
- A retryable status such as 503 is retried as the policy allows.
- When the status retries run out, the last response is returned.
- `response.raise_for_status()` raises `requests.exceptions.HTTPError` for a
  final 4xx/5xx.
- 1xx, 2xx and 3xx are not errors for `raise_for_status()`.

This makes it easy for the application to log and map errors from the final
status code in one place.

### 8.2 `raise_on_status=True`

```python
retry = create_retry(raise_on_status=True)
```

When status retries run out, `session.get()` usually raises
`requests.exceptions.RetryError` itself, and the caller may not get the final
response. If you need to map errors from the final 4xx/5xx, keeping the
default `False` is usually simpler.

### 8.3 Transport, policy and redirect exceptions

When the transport fails, the caller usually has no usable HTTP response and
`response.raise_for_status()` never runs, because `session.get()` already
raised. Common transport errors:

- `requests.exceptions.ConnectTimeout`
- `requests.exceptions.ConnectionError`
- `requests.exceptions.ReadTimeout`
- `requests.exceptions.ProxyError`
- `requests.exceptions.SSLError`

Policy or redirect limits can also make `session.get()` fail:

- `requests.exceptions.RetryError`
- `requests.exceptions.TooManyRedirects`

A `RetryError` from exhausted status retries can happen after several HTTP
responses were received, and `TooManyRedirects` also means a chain of redirect
responses arrived. They are not connection errors; do not assume they should
be handled like transport failures.

A bad URL can raise `MissingSchema`, `InvalidSchema` or `InvalidURL`. All of
them derive from `requests.exceptions.RequestException`, so a boundary layer
can catch `RequestException` first and narrow down as needed.

### 8.4 Logging the final failure and mapping exceptions

The example policy below logs a final 5xx as critical and a final 4xx as an
error, and treats connection failures and timeouts as system errors. Adjust
the categories to your domain; 401, 403, 404 and 429 can mean different things
in different systems.

```python
import logging

import requests


logger = logging.getLogger(__name__)


class BusinessApiError(Exception):
    pass


class SystemApiError(Exception):
    pass


def get_user(session: requests.Session, user_id: str) -> dict:
    try:
        response = session.get(f"https://api.example.com/v1/users/{user_id}")
        response.raise_for_status()
        return response.json()
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else None

        if status is not None and 400 <= status < 500:
            logger.error(
                "Upstream rejected the request",
                extra={"status_code": status},
                exc_info=True,
            )
            raise BusinessApiError(f"upstream returned HTTP {status}") from error

        logger.critical(
            "Upstream server failed after retries",
            extra={"status_code": status},
            exc_info=True,
        )
        raise SystemApiError(f"upstream returned HTTP {status}") from error
    except (requests.Timeout, requests.ConnectionError) as error:
        logger.critical(
            "Upstream connection failed after retries",
            exc_info=True,
        )
        raise SystemApiError("upstream is unavailable") from error
    except requests.RequestException as error:
        logger.error("Unexpected HTTP client error", exc_info=True)
        raise SystemApiError("HTTP request failed") from error
```

`get_user()` takes the session from its caller instead of creating one each
time. Create it once at the start of a worker or batch with
`with create_session(create_retry(), timeout=(3, 20)) as session:` and reuse
the same connection pool across calls; a new session per call repeats the TCP
and TLS handshake.

This code logs the final failure once, after all internal retries finished,
so you do not get one business alert per attempt. Do not log full URL query
strings, Authorization/Cookie headers, request bodies or unbounded response
bodies, to avoid leaking credentials and personal data.

## 9. Redirects

`redirect=0` in `create_retry()` turns off urllib3 Retry's redirect counting.
Requests still handles redirects with its own rules:

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    response = session.get(
        "https://api.example.com/start",
        allow_redirects=False,
    )
```

- `allow_redirects=False` stops automatic redirects for this request.
- `session.max_redirects` sets the Requests redirect limit.
- Redirects that happened are in `response.history`.
- Requests redirects do not count in urllib3 Retry history.
- This project does not block cross-origin redirects.

If a request carries sensitive credentials, understand how Requests handles
headers, auth and methods on redirect, and in high-security code turn off
automatic redirects or validate the target origin yourself.

## 10. `stream=True` and the response body

With the default `stream=False`, Requests reads the body before returning.
With `stream=True`, you must consume the whole body or close the response
before the session is closed:

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    with session.get(
        "https://api.example.com/large-file",
        stream=True,
    ) as response:
        response.raise_for_status()
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if chunk:
                process(chunk)
```

A response that is neither consumed nor closed cannot return its connection to
the pool in time, which slowly hurts connection reuse.

Once urllib3 has the response headers and is reading the body, a timeout,
reset or truncated body does not go back into the HTTPAdapter retry loop. With
`stream=False` the error may be raised before `session.get()` returns; with
`stream=True` it is usually raised when the application calls
`iter_content()`, `iter_lines()` or reads `response.raw`. The application must
handle a failure in the middle itself and decide whether to download again,
resume with a Range request, or give up.

## 11. Can the request body be sent again?

This project does not check whether a body can be replayed. These bodies may
already be consumed when a retry happens:

- generators or iterators
- file objects that were not rewound
- streaming uploads
- data generated dynamically and different each time

Even when the body can be read again, a write is only safe to retry if the
server treats it idempotently. Before enabling retries for POST, PUT, PATCH or
DELETE, make sure all of these hold:

1. The operation is idempotent, or the server supports reliable idempotency
   keys.
2. Every attempt uses the same idempotency key.
3. The body can be rewound or regenerated identically.
4. The business can accept sending again when the first request succeeded but
   the client never got the response.

## 12. Native Requests session features

`create_session()` returns a `requests.Session`, so headers, authentication,
cookies, TLS and proxies use the Requests API directly:

```python
with create_session(create_retry(), timeout=(3, 20)) as session:
    session.headers.update(
        {
            "Accept": "application/json",
            "User-Agent": "inventory-app/1.0",
        }
    )
    session.auth = ("user", "password")
    session.verify = "/path/to/ca-bundle.pem"
    session.trust_env = False
    session.max_redirects = 10

    response = session.get("https://api.example.com/v1/inventory")
    response.raise_for_status()
```

This project uses `HTTPAdapter`'s native pool defaults (at most 10
connections per host). If a multithreaded service needs a larger pool, mount a
new adapter with the same Retry; the factory's default timeout is not
affected:

```python
from requests.adapters import HTTPAdapter

retry = create_retry()
with create_session(retry, timeout=(3, 20)) as session:
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=50)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
```

## 13. Production checklist

Before going live, check each item:

- A timeout is set explicitly for the session or for each request.
- `total` and the category caps fit the overall SLA of the call chain.
- You know the longest wait that backoff and `Retry-After` can add.
- `allowed_methods` only contains methods that are truly safe and idempotent
  for your business.
- Retried writes use a stable idempotency key and a replayable body.
- With `raise_on_status=False`, callers really call `raise_for_status()` or
  check `response.status_code`.
- Every `stream=True` response is consumed or closed.
- Final failures are logged and mapped to the exceptions your business needs;
  logs do not leak sensitive data.
- The session lifecycle is clear, and the session is not a global singleton
  shared across threads or processes.
- If the business needs rate limiting, circuit breaking or an overall
  deadline, it is implemented outside this layer.

## 14. FAQ

### Does the second request in a session inherit retries used by the first?

No. Two logical requests share the connection pool, but urllib3 keeps a
separate Retry history for each request.

### Does a retry always use the same TCP connection?

Not necessarily. A healthy connection may be reused; a broken one is dropped
and the next attempt may open a new connection.

### Why was no exception raised after a 500?

The default is `raise_on_status=False`. After status retries the final
response is returned; call `response.raise_for_status()` or check the status
yourself.

### Why is a POST still retried after a connection failure?

A connection failure happens before the request was sent, so it is not limited
by `allowed_methods`. Status and read retries for POST are off by default.

### The timeout is 20 seconds, so why did the call take longer?

The read timeout applies to the read wait of each attempt. It is not an
overall deadline across attempts, backoff and `Retry-After`.

### Can 429 and 500 have different retry counts?

urllib3 Retry has no per-status counts. If you need them, implement an
explicit state machine in your business layer.

### Can I call this library directly from asyncio?

Not recommended. Requests, urllib3 retries and backoff sleeps all block the
event loop. This library only targets synchronous Requests workloads; if you
need to call it from an asyncio application, run the synchronous call in a
worker thread (for example via `asyncio.to_thread()`), or use an async-native
HTTP client library instead.

### Does this library do rate limiting or circuit breaking?

No. A connection pool is not a QPS limit, a concurrency limit, a token bucket
or a circuit breaker; use separate components for those.
