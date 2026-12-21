# Resilient HTTP Client

[![CI](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/resilient-http-client)](https://pypi.org/project/resilient-http-client/)
[![Python](https://img.shields.io/pypi/pyversions/resilient-http-client)](https://pypi.org/project/resilient-http-client/)

**English** | [日本語](https://github.com/elvinyao/httpclient-dev-tools/blob/main/README.ja.md) | [简体中文](https://github.com/elvinyao/httpclient-dev-tools/blob/main/README.zh-CN.md)

Minimal retry session factory for Requests.

It keeps Requests' native `Session`, `Response` and exception types untouched
and only adds a conservative urllib3 retry policy and a required default
timeout:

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

The package exposes three names:

```python
from resilient_http_client import Retry, create_retry, create_session
```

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

## Quickstart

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

This project deliberately does not add a custom client, a configuration model,
domain exceptions, attempt statistics, rate limiting, circuit breaking or an
overall deadline. Applications keep using Requests' native session, request and
response APIs for authentication, cookies, redirects, logging and error
mapping. Set `headers`, `auth`, `proxies`, `verify`, `cert`, `trust_env` or
`max_redirects` directly on the returned `requests.Session`.

Errors raised while reading the response body, after response headers have
arrived, are never retried automatically; handle them in your application
layer. See the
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
uv run mypy src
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
