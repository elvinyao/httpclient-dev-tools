# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/) (while below 1.0, minor versions may
contain breaking changes).

## [Unreleased]

## [0.6.0]

### Added

- `BaseApiClient`: a thread-safe base class for REST API clients. It uses one
  `requests.Session` per thread, logs retries to
  `resilient_http_client.<service_name>`, reports them to an optional `on_retry`
  callback, and accepts absolute URLs only for the origin of `base_url`.
- `RetryPolicy`: immutable retry settings with exact 2s, 4s, 8s backoff by
  default, which a native urllib3 `Retry` cannot express. Writes are repeated
  only if the request certainly never reached the server, unless the caller
  opts in.
- `ApiClientError` and its subclasses for transport, HTTP status and JSON
  decoding failures.
- `examples/service_clients.py` with clients for Jira, Confluence and
  Mattermost, and an API client guide in English, Japanese and Chinese.

`create_retry()` and `create_session()` are unchanged.

## [0.5.0]

First release intended for PyPI, focused exclusively on the Requests backend.

### Breaking

- The import package is renamed from `resilient_http` to
  `resilient_http_client` (for example
  `from resilient_http_client import create_retry, create_session`), so it
  matches the distribution name and does not collide with the unrelated
  `resilient-http` package on PyPI, which also installs `resilient_http`.
- `timeout` is now a required keyword-only argument of `create_session()`.
  Omitting it raises `TypeError`; pass `timeout=None` explicitly to disable
  timeouts.
- `create_retry()` now adds random jitter by default (`backoff_jitter=0.5`) and
  caps every `Retry-After` wait at 60 seconds (`retry_after_max=60`; previously
  no jitter and urllib3's 6-hour cap).
- Removed the earlier HTTPX and aiohttp backends and optional extras previously
  introduced on `main`; `resilient-http-client` now provides only the
  Requests/urllib3 retry session factory (`Retry`, `create_retry`,
  `create_session`).

### Added

- `create_retry()` exposes `backoff_max`, `backoff_jitter`, and
  `retry_after_max` for tuning retry backoff and `Retry-After` caps.
- English and Japanese documentation alongside the Chinese original.
- GitHub Actions CI (Python 3.9 to 3.13, lowest supported dependency versions,
  Ruff lint/format, strict `mypy` type checking, and packaging checks) and a
  release workflow that publishes to PyPI with Trusted Publishing.
- MIT license and full package metadata.

### Fixed

- `create_retry()` now rejects `bytes` and `bytearray` passed as
  `allowed_methods` with `TypeError` (consistent with rejecting `str`).
- Strict `mypy` typing compatibility for `_TimeoutSession` with
  `types-requests` while preserving `requests.Session` pickling behavior.

## [0.4.0] and earlier

Not published to PyPI. See the Git history.

[Unreleased]: https://github.com/elvinyao/httpclient-dev-tools/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/elvinyao/httpclient-dev-tools/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/elvinyao/httpclient-dev-tools/releases/tag/v0.5.0
