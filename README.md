# Resilient HTTP Client

[![CI](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/resilient-http-client)](https://pypi.org/project/resilient-http-client/)
[![Python](https://img.shields.io/pypi/pyversions/resilient-http-client)](https://pypi.org/project/resilient-http-client/)

**English** | [日本語](https://github.com/elvinyao/httpclient-dev-tools/blob/main/README.ja.md) | [简体中文](https://github.com/elvinyao/httpclient-dev-tools/blob/main/README.zh-CN.md)

Building blocks for calling HTTP APIs reliably with Requests. Choose one of two
independent layers:

| You want | Use | Guide |
| --- | --- | --- |
| A thread-safe client class for a REST API, with retries, logging and structured errors | `BaseApiClient`, `RetryPolicy` | [API client guide](https://github.com/elvinyao/httpclient-dev-tools/blob/main/docs/en/api-client.md) |
| A plain `requests.Session` that retries | `create_retry()`, `create_session()` | [Usage guide](https://github.com/elvinyao/httpclient-dev-tools/blob/main/docs/en/usage.md) |

## API client

Subclass `BaseApiClient` once per service and share one instance between
threads:

```python
from requests.auth import HTTPBasicAuth

from resilient_http_client import ApiClientError, ApiNotFoundError, BaseApiClient


class JiraClient(BaseApiClient):
    service_name = "jira"

    def get_issue(self, key):
        return self.request_json("GET", f"/rest/api/2/issue/{key}")


jira = JiraClient("https://example.com/jira", auth=HTTPBasicAuth("user", "password"))

try:
    issue = jira.get_issue("OPS-42")
except ApiNotFoundError:
    issue = None
except ApiClientError as error:
    print(error.status_code, error.attempts, error)
    raise
```

- Up to 3 retries after 2, 4 and 8 seconds plus jitter, honoring `Retry-After`.
- Only `GET`, `HEAD` and `OPTIONS` retry on `429`, `500`, `502`, `503`, `504`
  and on broken connections. A write is repeated only if it certainly never
  reached the server, unless you pass `retry=True` for that call.
- Each thread has its own `requests.Session`.
- Retries are logged to `resilient_http_client.<service_name>`; there is no
  logger to pass in.
- A call that still fails raises a subclass of `ApiClientError`.

[examples/service_clients.py](https://github.com/elvinyao/httpclient-dev-tools/blob/main/examples/service_clients.py)
contains clients for Jira, Confluence and Mattermost to copy and adapt.

## Session factory

`create_session()` keeps Requests' native `Session`, `Response` and exception
types untouched and only adds a conservative urllib3 retry policy and a required
default timeout:

- At most 3 retries after the first attempt.
- Status and read retries only for `GET`, `HEAD` and `OPTIONS` by default.
  Connection failures happen before the request is sent, so they are still
  retried for any method.
- Retries on status `429`, `500`, `502`, `503` and `504`.
- Exponential backoff with factor `0.5`, random jitter, and `Retry-After`
  support. A single `Retry-After` wait is capped at 60 seconds by default, so
  one upstream header cannot park a worker for hours.
- Every `create_session()` call creates an independent `requests.Session` and
  its own `HTTPAdapter` connection pools.
- `timeout` is a required keyword-only argument: pass a positive number or a
  `(connect, read)` tuple (either item may be `None`). To disable timeouts
  explicitly, pass `timeout=None`. Leaving it out raises `TypeError`.

## Installation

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

Python 3.9 or newer is supported (tested on 3.9 to 3.13).

## Session factory quickstart

The example below sends a single request to stay short. A real service should
create the session once at startup, reuse it for every call, and close it on
shutdown. Creating one per call repeats the TCP and TLS handshake and defeats
the connection pool. The usage guide shows the full pattern in its `get_user()`
example.

```python
import requests

from resilient_http_client import create_retry, create_session


try:
    with create_session(create_retry(), timeout=(3, 20)) as session:
        response = session.get("https://api.example.com/health")
        response.raise_for_status()
        data = response.json()
except requests.RequestException:
    # Log the final failure, map it to a domain error, or degrade gracefully.
    raise
```

Full guide: [Usage guide](https://github.com/elvinyao/httpclient-dev-tools/blob/main/docs/en/usage.md).

## Scope

The package contains no service-specific clients, rate limiting, circuit breaking
or async support.

The session factory also leaves base URLs, logging, error mapping and overall
deadlines to the application. Set `headers`, `auth`, `proxies`, `verify`,
`cert`, `trust_env` or `max_redirects` directly on the returned
`requests.Session`. Its sessions never retry errors raised while reading the
response body, after response headers have arrived. See the
[usage guide](https://github.com/elvinyao/httpclient-dev-tools/blob/main/docs/en/usage.md)
for retry semantics, timeouts, error handling, streaming and production notes.

## Development

The project uses uv for dependencies and the lockfile:

```bash
uv sync --frozen
uv lock --check
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv build
```

Auto-fix and format:

```bash
uv run ruff check . --fix
uv run ruff format .
```

The tests use a local HTTP server and never reach the public internet. Release
steps are in
[RELEASING.md](https://github.com/elvinyao/httpclient-dev-tools/blob/main/RELEASING.md),
and changes are listed in the
[changelog](https://github.com/elvinyao/httpclient-dev-tools/blob/main/CHANGELOG.md).

## License

[MIT](https://github.com/elvinyao/httpclient-dev-tools/blob/main/LICENSE)
