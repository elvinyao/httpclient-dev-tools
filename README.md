# Resilient HTTP Client

[![CI](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml/badge.svg)](https://github.com/elvinyao/httpclient-dev-tools/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/resilient-http-client)](https://pypi.org/project/resilient-http-client/)
[![Python](https://img.shields.io/pypi/pyversions/resilient-http-client)](https://pypi.org/project/resilient-http-client/)

**English** | [日本語](https://github.com/elvinyao/httpclient-dev-tools/blob/main/README.ja.md) | [简体中文](https://github.com/elvinyao/httpclient-dev-tools/blob/main/README.zh-CN.md)

Small retry factories for Requests, HTTPX and aiohttp.

Each backend keeps its own client, response and exception types. The
factories only add a retry policy and a timeout, with defaults that are as
close as the three libraries allow:

- At most 3 retries after the first attempt.
- Status and read retries only for `GET`, `HEAD` and `OPTIONS` by default.
  Requests and aiohttp still retry connection failures for any method; see the
  backend comparison.
- Retries on status `429`, `500`, `502`, `503` and `504`.
- Exponential backoff with factor `0.5`, random jitter, and `Retry-After`
  support. A single `Retry-After` wait is capped at 60 seconds by default, so
  one upstream header cannot park a worker for hours.
- Every factory call creates its own client and connection pool. When you pass
  your own HTTPX transport, do not reuse it elsewhere.
- `timeout` is a required argument: pass a number, a tuple or the library's
  native timeout object. To really disable timeouts, pass `timeout=None`
  explicitly. Leaving it out raises `TypeError`.

The package root exposes the Requests API. HTTPX and aiohttp live in their own
submodules so their `Retry` types and factories never mix:

```python
# Requests
from resilient_http_client import Retry, create_retry, create_session

# HTTPX
from resilient_http_client.httpx import (
    Retry,
    create_async_client,
    create_client,
    create_retry,
)

# aiohttp
from resilient_http_client.aiohttp import Retry, create_retry, create_session
```

## Installation

The Requests backend is part of the base install:

```bash
pip install resilient-http-client
# or
uv add resilient-http-client
```

Add the HTTPX backend, the aiohttp backend, or both:

```bash
pip install 'resilient-http-client[httpx]'
pip install 'resilient-http-client[aiohttp]'
pip install 'resilient-http-client[all]'
```

To use a version that is not on PyPI yet, install from GitHub and pin a tag or
commit:

```bash
uv add 'resilient-http-client @ git+https://github.com/elvinyao/httpclient-dev-tools@<tag-or-commit>'
```

Python 3.9 or newer is supported (tested on 3.9 to 3.13).

## Quickstart

The examples below send a single request to stay short. A real service should
create the session or client once at startup, reuse it for every call, and
close it on shutdown. Creating one per call repeats the TCP and TLS handshake
and defeats the connection pool. Each backend guide shows the full pattern in
its `get_user()` example.

### Requests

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

Full guide: [Requests backend](https://github.com/elvinyao/httpclient-dev-tools/blob/main/docs/en/usage.md).

### HTTPX

Synchronous client:

```python
import httpx

from resilient_http_client.httpx import create_client, create_retry


try:
    with create_client(create_retry(), timeout=(3, 20)) as client:
        response = client.get("https://api.example.com/health")
        response.raise_for_status()
        data = response.json()
except httpx.HTTPError:
    raise
```

The async client uses the same policy:

```python
import httpx

from resilient_http_client.httpx import create_async_client, create_retry


async def fetch_health() -> dict:
    try:
        async with create_async_client(
            create_retry(),
            timeout=(3, 20),
        ) as client:
            response = await client.get("https://api.example.com/health")
            response.raise_for_status()
            return response.json()
    except httpx.HTTPError:
        raise
```

Full guide: [HTTPX backend](https://github.com/elvinyao/httpclient-dev-tools/blob/main/docs/en/httpx.md).

### aiohttp

```python
import aiohttp

from resilient_http_client.aiohttp import create_retry, create_session


async def fetch_health() -> dict:
    try:
        async with create_session(
            create_retry(),
            timeout=(3, 20),
        ) as session:
            async with session.get(
                "https://api.example.com/health",
            ) as response:
                response.raise_for_status()
                return await response.json()
    except aiohttp.ClientError:
        raise
```

Full guide: [aiohttp backend](https://github.com/elvinyao/httpclient-dev-tools/blob/main/docs/en/aiohttp.md).

## Differences to know before picking a backend

Similar factories do not hide what the underlying libraries really do:

- Requests and aiohttp use `urllib3.util.Retry`, with separate `connect`,
  `read`, `status` and `other` budgets. HTTPX uses `httpx_retries.Retry`,
  which only has `total`.
- In Requests and aiohttp, connection retries ignore `allowed_methods`. In
  HTTPX, `allowed_methods` gates status retries and every transport error.
- Requests and aiohttp follow redirects for GET by default (not for HEAD);
  HTTPX does not.
- Timeout fields and per-request overrides differ between the three.
- Errors raised while reading the response body, after the headers arrived,
  are never retried automatically by any backend.

The full matrix and migration notes are in the
[backend comparison](https://github.com/elvinyao/httpclient-dev-tools/blob/main/docs/en/comparison.md).

## Scope

This project deliberately does not add a custom client, a configuration model,
domain exceptions, attempt statistics, rate limiting, circuit breaking or an
overall deadline. Applications keep using the native request and response APIs
of Requests, HTTPX and aiohttp for authentication, cookies, redirects, logging
and error mapping. The factories take a retry policy and a timeout; everything
else is configured the native way:

- Requests: set `headers`, `auth`, `proxies`, `verify` or `cert` directly on the
  returned session.
- HTTPX: pass a native transport with `transport=` for proxies, TLS, HTTP/2 or
  pool limits; set `base_url`, `headers`, `auth` and `event_hooks` on the
  returned client.
- aiohttp: any other `ClientSession` argument (`base_url`, `headers`,
  `connector`, `trust_env`, `trace_configs`, ...) is passed through by
  `create_session()`.

## Development

The project uses uv for dependencies and the lockfile:

```bash
uv sync --all-extras
uv lock --check
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv build
```

Auto-fix and format:

```bash
uv run ruff check . --fix
uv run ruff format .
```

The tests use a local HTTP server or controlled transports and never reach the
public internet. Release steps are in
[RELEASING.md](https://github.com/elvinyao/httpclient-dev-tools/blob/main/RELEASING.md),
and changes are listed in the
[changelog](https://github.com/elvinyao/httpclient-dev-tools/blob/main/CHANGELOG.md).

## License

[MIT](https://github.com/elvinyao/httpclient-dev-tools/blob/main/LICENSE)
