# Requests, HTTPX and aiohttp backends compared

**English** | [日本語](../ja/comparison.md) | [简体中文](../zh/comparison.md)

The three backends share a similar factory shape and conservative defaults,
but they do not hide real differences between the underlying libraries just to
look alike. When choosing a backend, start from your application's
concurrency model and exception hierarchy, then check that retry budgets, the
method gate, timeouts and redirects match what your business expects.

- [Requests guide](usage.md)
- [HTTPX guide](httpx.md)
- [aiohttp guide](aiohttp.md)

## 1. Quick choice

| Situation | Backend | Why |
|---|---|---|
| Existing synchronous Requests application | Requests | Smallest change; uses the mature urllib3 Retry directly |
| New synchronous application that wants the HTTPX API | HTTPX sync | Native HTTPX client and exceptions; the policy only has `total`, which is simpler |
| Needs both sync and async with a similar API | HTTPX | One Retry works for both Client and AsyncClient |
| Existing asyncio/aiohttp application | aiohttp | Native ClientSession, connector, response and exceptions |
| Async and must separate connect/read/status budgets | aiohttp | Reuses urllib3's per-category budgets; HTTPX only has `total` |
| Needs a native cumulative total timeout in the client | aiohttp | `ClientTimeout(total=...)` covers the whole high-level request |

If an application already builds authentication, proxies, tracing, test
doubles and error mapping around one client, it usually should not switch the
underlying client just for retries.

## 2. API and implementation matrix

| Item | Requests | HTTPX | aiohttp |
|---|---|---|---|
| Install | base package | `[httpx]` extra | `[aiohttp]` extra |
| Import | `resilient_http_client` | `resilient_http_client.httpx` | `resilient_http_client.aiohttp` |
| Retry type | `urllib3.util.Retry` | `httpx_retries.Retry` | `urllib3.util.Retry` |
| Factory | `create_session` | `create_client` / `create_async_client` | `create_session` |
| Returns | `requests.Session` | `httpx.Client` / `AsyncClient` | `aiohttp.ClientSession` |
| Sync/async | sync | both | async |
| Where retry hooks in | `HTTPAdapter` | `RetryTransport` | client middleware |
| Each factory call | new session, adapters, pool | by default new client, transport, pool | new session, connector, pool |
| Default retries | 3; at most 4 sends | 3; at most 4 sends | 3; at most 4 sends |
| Default methods | `GET/HEAD/OPTIONS` | `GET/HEAD/OPTIONS` | `GET/HEAD/OPTIONS` |
| Default statuses | `429/500/502/503/504` | `429/500/502/503/504` | `429/500/502/503/504` |
| Default backoff factor | 0.5 | 0.5 | 0.5 |
| When status retries run out | return final response | return final response | return final response |

`Retry` types with the same name are not interchangeable. In particular, do
not pass the root package's urllib3 Retry to the HTTPX factories.

## 3. Retry budgets

### Requests and aiohttp: total budget plus category budgets

Both support:

```python
create_retry(
    total=5,
    connect=3,
    read=1,
    status=2,
    other=0,
)
```

Category budgets and `total` apply together, and the first one to run out
stops retrying. Mixed failures also share the total budget.
`connect/read/status=None` means no separate cap for that category; `total`
still applies.

### HTTPX: total budget only

`httpx_retries.Retry` 0.4.6 only has `total`:

```python
from resilient_http_client.httpx import create_retry


retry = create_retry(total=5)
```

Status responses and every allowed transport exception share that one budget.
You cannot set connect, read and status counts separately, and there is no
urllib3-style `other` category.

In the HTTPX helper, `retry_on_exceptions=None` or an empty set disables
exception retries; status retries are still controlled by `status_forcelist`.
The common way to turn all retries off is still `total=0`.

## 4. The key difference in `allowed_methods`

| Failure | Requests | HTTPX | aiohttp |
|---|---:|---:|---:|
| Connect timeout, DNS failure, connection refused | **not** limited by methods | **limited** by methods | **not** limited by methods |
| Read/protocol failure before response headers | limited | limited | limited |
| Status in `status_forcelist` | limited | limited | limited |

The default methods do not include POST, so:

- In Requests and aiohttp, a POST that fails in the connect phase can still be
  retried; they consider the request not yet sent.
- In HTTPX, a POST never enters the RetryTransport retry loop, so connect
  failures are not retried either.
- None of the three retries retryable statuses for POST by default.

In urllib3, `allowed_methods=None` and an empty set both mean "allow every
method". The HTTPX helper rejects an empty set, because httpx-retries 0.4.6
replaces it with its own upstream default. The common way to turn all retries
off is `total=0`.

## 5. `Retry-After` and backoff

| Behaviour | Requests | HTTPX | aiohttp |
|---|---|---|---|
| How it waits | blocks the current thread | sync blocks; async does not | `asyncio.sleep`, non-blocking |
| Can the header alone trigger a retry | yes, for the statuses urllib3 applies it to | no; the status must be in the force list | yes, for the statuses urllib3 applies it to |
| Extra statuses it applies to | `413/429/503` | none | `413/429/503` |
| Invalid header | Requests `InvalidHeader` | warning, then backoff | falls back to backoff |
| Helper wait cap | `retry_after_max=60s` | `max_backoff_wait=60s` | `retry_after_max=60s` |
| Helper jitter | adds 0 to 0.5 seconds | fraction 1.0 (full jitter) | adds 0 to 0.5 seconds |

The jitter means different things in the two Retry types: urllib3's
`backoff_jitter` is a number of random seconds added to the wait;
httpx-retries 0.4.6's `backoff_jitter` is a fraction from `0` to `1`.

With the default `backoff_factor=0.5` and ignoring jitter, the typical
sequences differ: urllib3 is about `0s, 1s, 2s`; httpx-retries 0.4.6 is about
`1s, 2s, 4s`. For every backend, include backoff and `Retry-After` in the
overall SLA.

## 6. Redirects

| Behaviour | Requests | HTTPX | aiohttp |
|---|---|---|---|
| GET default | follows | does not follow | follows |
| HEAD default | does not follow | does not follow | does not follow |
| Per-request switch | `allow_redirects=` | `follow_redirects=` | `allow_redirects=` |
| History | `response.history` | `response.history` | `response.history` |

The Requests/aiohttp helper always sets `redirect=0`, which only turns off
urllib3 Retry's redirect counting; the native client still handles redirects.
HTTPX Retry has no redirect budget, and redirects are also handled at the
client level.

Every redirect hop is a new underlying request with a fresh retry budget. With
automatic redirects on, one high-level call can therefore send more than
`total + 1` requests. aiohttp defaults to `max_redirects=10`; Requests uses
`session.max_redirects`; HTTPX uses its own native redirect limit and
exceptions.

## 7. Timeout mapping

### 7.1 Factory defaults and common values

| Factory argument | Requests | HTTPX | aiohttp |
|---|---|---|---|
| omitted | `TypeError` (required) | `TypeError` (required) | `TypeError` (required) |
| explicit `None` | no connect/read timeout | switches off HTTPX's native 5 s timeout | switches off aiohttp's native 5 min / 30 s timeouts |
| `timeout=5` | 5 s connect and read | 5 s connect/read/write/pool | 5 s connect/sock_connect/sock_read; total=None |
| `timeout=(3, 20)` | connect=3, read=20 | connect=3, read=20; write/pool=None | connect/sock_connect=3, sock_read=20; total=None |
| native advanced type | native values Requests/urllib3 accept | `httpx.Timeout` | `aiohttp.ClientTimeout` |

All three factories require `timeout`: leaving it out fails at once instead of
silently waiting forever. An explicit `None` means the caller confirmed they
want no timeout. Pass real values in production.

The aiohttp factory only accepts finite, non-bool numbers greater than 0 in
its Requests-style number or tuple; pass a native `ClientTimeout` if you need
aiohttp's own special timeout values. The HTTPX factory normalises 2-, 3- and
4-tuples into the four phase fields and rejects other tuple lengths.

### 7.2 Per-request overrides

- Requests: omitted inherits the factory value; a number or tuple overrides;
  explicit `None` switches it off.
- HTTPX: omitted inherits the client value; a number, `httpx.Timeout` or tuple
  overrides; explicit `None` switches it off.
- aiohttp: omitted inherits the session value; the per-request argument
  follows aiohttp's native rules. A number is a cumulative **total timeout**
  over the middleware retries, not separate connect/read timeouts; pass
  `aiohttp.ClientTimeout` for fine-grained overrides. Explicit `None` turns the
  timeout off for that request.

The aiohttp factory's `(connect, read)` tuple is only for creating the session
and cannot be used as a per-request `session.get(..., timeout=(...))` override.

### 7.3 Is there an overall deadline?

- The Requests and HTTPX factory timeouts are per-phase limits of each
  physical attempt. Retries, backoff, `Retry-After` and redirects add up; there
  is no built-in overall deadline.
- The aiohttp factory's number and tuple forms also set `total=None`. But the
  application can pass `aiohttp.ClientTimeout(total=...)` so aiohttp enforces a
  cumulative limit over the retries, backoff, redirects and body reading of one
  high-level request.

## 8. Status and exceptions

| Final result | Requests | HTTPX | aiohttp |
|---|---|---|---|
| Checking a 4xx/5xx response | `response.raise_for_status()` | `response.raise_for_status()` | `response.raise_for_status()` |
| Status exception | `requests.HTTPError` | `httpx.HTTPStatusError` | `aiohttp.ClientResponseError` |
| connect/read retries exhausted | native Requests exception | native HTTPX exception | original aiohttp exception |
| `raise_on_status=True` | may raise `requests.RetryError` | option not supported | raises aiohttp `ClientResponseError` |

HTTPX Retry has no `raise_on_status`; when status retries run out the last
response is always returned. The aiohttp middleware only maps exceptions to
urllib3 categories internally and raises the original aiohttp exception again
when the retries run out. When aiohttp gets an invalid `Retry-After`, it falls
back to exponential backoff and exposes no urllib3 exception.

Your business layer should log the final failure once, after all internal
attempts, and then map each backend's native exceptions to domain exceptions.
Do not write one generic function that catches all three exception
hierarchies; handle them at each business client's boundary.

## 9. Streaming, response body and request body

All three hook their retries in before the response headers return:

- Requests: urllib3's `HTTPAdapter`.
- HTTPX: `RetryTransport.handle_request()`.
- aiohttp: the client middleware calling the underlying handler.

So once the headers have arrived, a timeout, reset or truncation while reading
the body is never retried transparently:

| Backend | Recommended response lifecycle |
|---|---|
| Requests | `with session.get(..., stream=True) as response` |
| HTTPX | `with client.stream(...)` / `async with client.stream(...)` |
| aiohttp | `async with session.get(...) as response` |

The application must consume or close the response inside the context, or it
holds a pooled connection.

A retry may also send the request body again. Buffered content such as bytes
or JSON can usually be replayed; generators, iterators, file streams, async
generators and streaming uploads cannot be assumed replayable. Before
retrying write methods, confirm that the remote side is idempotent, the
idempotency key is stable, and the body can be read again.

## 10. Lifecycle and concurrency model

| Item | Requests | HTTPX | aiohttp |
|---|---|---|---|
| Context | `with` | `with` / `async with` | `async with` |
| Where to create | ordinary sync code | sync code or a running loop | must be a running event loop |
| Close | `session.close()` | `client.close()` / `await aclose()` | `await session.close()` |
| Event loop | N/A | AsyncClient follows HTTPX's rules | session is bound to the loop that created it |

Requests on the same client or session share the connection pool and client
state, but retry history is per request. Default factory calls create fully
separate pools; closing one does not affect another. HTTPX accepts one
unwrapped native sync/async transport to configure proxies, TLS, HTTP/2 or the
pool; ownership moves to the client, so it cannot be reused across factories.
The default HTTPX RetryTransport also bypasses the client-level automatic
proxy discovery from environment variables, so configure the underlying
transport explicitly when you depend on a proxy.

aiohttp has one more native rule that is easy to miss: a per-request
`middlewares=` **replaces** the session's middleware list instead of adding to
it. `middlewares=()`, or any list without this project's retry middleware,
bypasses retries. Since the retry middleware is private, applications should
leave this per-request argument out. `create_session()` itself rejects
`middlewares=` and passes every other `aiohttp.ClientSession` argument
(`base_url`, `headers`, `connector`, ...) through unchanged.

## 11. Migration checklist

From Requests to HTTPX:

- Remove the `connect/read/status/other` category arguments and keep only
  `total`.
- Re-check POST connect failures: HTTPX does not retry them by default.
- Decide explicitly whether to use `follow_redirects=True`.
- Map `requests.RequestException` handling to the `httpx.HTTPError` hierarchy.
- Switch streaming to `client.stream()`.
- Re-check the backoff sequence, jitter and `Retry-After` cap.

From Requests to aiohttp:

- Make business calls, the lifecycle and body reading fully async.
- Retry arguments mostly carry over; the connect/read/status categories still
  exist.
- Per-request timeout tuples do not carry over; use `aiohttp.ClientTimeout`.
- Set `ClientTimeout(total=...)` explicitly when you need an overall deadline.
- Map exceptions to aiohttp types; an invalid `Retry-After` falls back to
  backoff in aiohttp instead of raising.
- Do not pass request-level `middlewares` that override the session's
  retries.

With any backend, verify again: the actual number of sends, non-idempotent
writes, body replay, redirect chains, total time including timeouts, final
exceptions, and that connection pools are closed.
