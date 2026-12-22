# API client guide

**English** | [日本語](../ja/api-client.md) | [简体中文](../zh/api-client.md)

`BaseApiClient` is a base class for REST API clients. Subclass it once per
service and share one instance across the process. It handles URLs, one session
per thread, retries, logging and errors. Subclasses only add authentication,
error message parsing and business methods.

If you only need a native `requests.Session` with retries, see the
[usage guide](usage.md).

## 1. Writing a client

```python
from requests.auth import HTTPBasicAuth

from resilient_http_client import BaseApiClient


class JiraClient(BaseApiClient):
    service_name = "jira"
    request_id_headers = ("X-AREQUESTID",)

    def parse_error_message(self, response):
        return "; ".join(response.json()["errorMessages"])

    def get_issue(self, key):
        return self.request_json("GET", f"/rest/api/2/issue/{key}")

    def search(self, jql):
        # A read-only POST: declare this call safe to retry.
        return self.request_json("POST", "/rest/api/2/search", json={"jql": jql}, retry=True)

    def create_issue(self, fields):
        # Not idempotent: retried only if the request was certainly not sent.
        return self.request_json("POST", "/rest/api/2/issue", json={"fields": fields})


jira = JiraClient("https://example.com/jira", auth=HTTPBasicAuth("user", "password"))
issue = jira.get_issue("OPS-42")
```

Complete examples for Jira, Confluence and Mattermost are in
[examples/service_clients.py](../../examples/service_clients.py). Copy them into
your application and adapt them; they are not installed with the package.

`request()` and `get()`, `post()`, `put()`, `patch()` and `delete()` return the
native `requests.Response`. `request_json()` returns the decoded JSON, or `None`
for an empty body.

## 2. What is retried

By default a call is retried up to 3 times, after 2, 4 and 8 seconds, plus 0 to
0.5 seconds of random jitter each time.

| Failure | GET / HEAD / OPTIONS | POST / PUT / PATCH / DELETE |
| --- | --- | --- |
| Request not sent: DNS failure, connection refused, connect timeout | Retried | Retried |
| Request may have been processed: disconnect, read timeout, broken body | Retried | **Not retried** |
| Status 429, 500, 502, 503, 504 | Retried | Not retried |
| Other 4xx, TLS errors, proxy errors | Not retried | Not retried |

Every retry sends exactly the same request. A body that cannot be rewound, such
as a generator, disables retries for that call.

Use `retry` to override this for one call:

| Value | Meaning |
| --- | --- |
| `None` (default) | Use the client's policy |
| `True` | This call is idempotent; retry it like a GET |
| `False` | Send once; do not even retry connection failures |
| `RetryPolicy(...)` | Use another policy for this call |

## 3. `RetryPolicy`

```python
from resilient_http_client import RetryPolicy

policy = RetryPolicy(max_retries=3, retry_statuses={429, 500}, base_delay=2, jitter=0)
```

| Parameter | Default | Effect |
| --- | --- | --- |
| `max_retries` | `3` | Retries after the first request |
| `allowed_methods` | GET, HEAD, OPTIONS | Methods treated as idempotent |
| `retry_statuses` | 429, 500, 502, 503, 504 | Statuses retried for idempotent methods |
| `always_retry_statuses` | empty | Statuses retried for every method, including POST |
| `base_delay`, `multiplier` | `2.0`, `2.0` | First wait in seconds and growth factor |
| `max_delay` | `30.0` | Upper bound for one exponential wait |
| `jitter` | `0.5` | Largest random extra wait; `0` gives exactly 2, 4, 8 seconds |
| `retry_after_max` | `60.0` | Longest `Retry-After` worth waiting for |
| `max_elapsed` | `120.0` | Start no retry after this much total time |

- `Retry-After` is a minimum wait. If the server asks for more than
  `retry_after_max`, the call fails at once instead of retrying too early, and
  the error keeps the original value in `retry_after`.
- `max_elapsed` does not interrupt a request in progress, so it is not a hard
  deadline.
- `always_retry_statuses={429}` suits bulk writes, provided the server
  guarantees that a 429 request was not processed.

## 4. Errors

A call that still fails after its retries raises an exception. It never returns
an error object, so a returned value is always a success.

```text
ApiClientError
├── ApiTransportError        no usable HTTP response
│   ├── ApiTimeoutError
│   └── ApiConnectionError
├── ApiHttpError             the server answered with an error status
│   ├── ApiAuthError         401, 403
│   ├── ApiNotFoundError     404
│   ├── ApiRateLimitError    429
│   └── ApiServerError       5xx
└── ApiDecodeError           a successful response was not valid JSON, such as a login page
```

```python
try:
    issue = jira.get_issue("OPS-42")
except ApiNotFoundError:
    issue = None
except ApiClientError as error:
    logger.exception("Jira failed: status=%s request_id=%s", error.status_code, error.request_id)
    raise
```

- Every error has `service`, `method`, `path`, `attempts`, `status_code` and
  `request_id`.
- `ApiHttpError` also has `response`, `error_message` and `retry_after`.
- When `ApiTransportError.request_sent` is `False`, the request certainly never
  reached the server.
- The original Requests exception is in `__cause__`.
- Invalid arguments, such as a malformed URL, raise native exceptions such as
  `ValueError`, not `ApiClientError`.

Writes do not follow redirects by default, because following one usually turns
the write into a GET. A redirect raises `ApiHttpError` instead. Common causes
are a `base_url` with `http://` or an expired login.

## 5. Retrying non-idempotent calls yourself

When the result of a write is unclear, check whether the previous attempt
succeeded before sending it again:

```python
def create_once(jira, fields, label):
    for attempt in range(3):
        if attempt:
            time.sleep(5 * attempt)
        found = jira.search(f'labels = "{label}"')["issues"]
        if found:
            return found[0]
        try:
            return jira.create_issue({**fields, "labels": [label]})
        except (ApiTransportError, ApiServerError) as error:
            last_error = error
    raise last_error
```

Jira's search index lags slightly behind, so this makes duplicates less likely
but cannot rule them out.

## 6. Logging

There is no logger argument. Each client logs to
`resilient_http_client.<service_name>`, and the application configures levels
and handlers:

```python
logging.basicConfig(level=logging.INFO)
logging.getLogger("resilient_http_client.jira").setLevel(logging.DEBUG)
```

| Level | Content |
| --- | --- |
| `DEBUG` | Every response received |
| `WARNING` | Every retry, such as `jira GET /rest/api/2/issue/OPS-42 failed (HTTP 503), attempt 1/4, retrying in 2.3s` |

- The final failure is raised, not logged, so the application can log it once.
- Retry records carry `http_service`, `http_method`, `http_path`, `http_status`,
  `http_attempt`, `http_max_attempts`, `http_retry_reason` and
  `http_retry_delay` for JSON logging.
- This library's log and error messages leave out the query string, headers and
  body. The text of `__cause__` can contain the query string, though, and
  `logger.exception()` prints it, so do not put secrets in the query.

For metrics or alerts, use the `on_retry` callback, which receives a
`RetryEvent`:

```python
jira = JiraClient(url, on_retry=lambda event: metrics.increment("retry", tags=[event.service]))
```

## 7. Threads and lifecycle

- Create one instance per service at startup and share it between all threads.
  Each thread uses its own `requests.Session`, which is released when the thread
  ends.
- Subclasses must not store per-request data on `self`.
- A custom `auth` object is shared by all threads, so it must be thread-safe
  too.
- On shutdown call `close()` or use `with`. Requests in progress finish, waiting
  retries stop at once and raise their last failure, and new requests raise
  `RuntimeError`.
- A forked child process creates new sessions automatically.
- Cookies set by the server are dropped by default. Pass `persist_cookies=True`
  if the login depends on them; they are still kept separately per thread.

## 8. Other extension points

| Method | Purpose |
| --- | --- |
| `parse_error_message(response)` | Extract the message from an error response. If it raises, the HTTP error is still reported |
| `parse_retry_after(response)` | Override it if the service uses another rate limit header |
| `configure_session(session)` | Set `verify`, `cert`, `proxies` and so on; called once per thread |

An absolute URL, such as a pagination link, is accepted only if its scheme, host
and port match `base_url`, so credentials never go to another server. Escape
external input with `urllib.parse.quote(value, safe="")` before adding it to a
path.
