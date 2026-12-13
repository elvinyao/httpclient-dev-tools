# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/) (while below 1.0, minor versions may
contain breaking changes).

## [Unreleased]

## [0.5.0]

First release intended for PyPI.

### Breaking

- The import package is renamed from `resilient_http` to
  `resilient_http_client` (for example
  `from resilient_http_client import create_retry, create_session`), so it
  matches the distribution name and does not collide with the unrelated
  `resilient-http` package on PyPI, which also installs `resilient_http`.
- `timeout` is now a required keyword argument of every factory
  (`create_session()`, `create_client()`, `create_async_client()`, aiohttp
  `create_session()`). Omitting it raises `TypeError`; pass `timeout=None`
  explicitly to disable timeouts.
- `create_retry()` now adds random jitter by default and caps every
  `Retry-After` wait at 60 seconds (previously no jitter, and urllib3's
  6-hour cap or httpx-retries' 120-second cap).

### Added

- `create_retry()` exposes `backoff_max`, `backoff_jitter` and
  `retry_after_max` (Requests, aiohttp) and `backoff_jitter`,
  `max_backoff_wait` (HTTPX).
- aiohttp `create_session()` passes any other `aiohttp.ClientSession`
  argument (`base_url`, `headers`, `connector`, `trust_env`, ...) through.
  `middlewares=` is rejected because it would replace the retry middleware.
- English and Japanese documentation alongside the Chinese original.
- GitHub Actions CI (Python 3.9 to 3.13, lowest supported dependency
  versions, lint, packaging checks) and a release workflow that publishes to
  PyPI with Trusted Publishing.
- MIT license and full package metadata.

### Changed

- aiohttp support widened from `>=3.13.5,<3.14` to `>=3.12,<4`.

### Fixed

- aiohttp: an invalid `Retry-After` header (for example `1.5`) now falls back
  to exponential backoff instead of raising `urllib3.exceptions.InvalidHeader`.

## [0.4.0] and earlier

Not published to PyPI. See the Git history.

[Unreleased]: https://github.com/elvinyao/httpclient-dev-tools/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/elvinyao/httpclient-dev-tools/releases/tag/v0.5.0
