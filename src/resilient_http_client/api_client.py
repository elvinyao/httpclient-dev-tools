"""Thread-safe base class for synchronous REST API clients.

Subclass :class:`BaseApiClient` once per service. The base class owns the URL,
sessions, retries, logging and errors; subclasses add authentication, error
message parsing and business methods.
"""

from __future__ import annotations

import email.utils
import logging
import math
import os
import threading
import time
import weakref
from collections.abc import Callable, Mapping
from http.cookiejar import DefaultCookiePolicy
from typing import Any, Literal, Optional, TypeVar, Union
from urllib.parse import urlsplit

import requests
from requests.auth import AuthBase
from urllib3.exceptions import HTTPError as Urllib3HTTPError
from urllib3.exceptions import LocationParseError, MaxRetryError, NewConnectionError, ReadTimeoutError
from urllib3.util import Retry, parse_url

from .client import create_session
from .errors import (
    ApiConnectionError,
    ApiDecodeError,
    ApiHttpError,
    ApiTimeoutError,
    ApiTransportError,
    http_error_class,
)
from .policy import RetryEvent, RetryPolicy

__all__ = ["BaseApiClient"]

_LOGGER_ROOT = "resilient_http_client"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_NO_RETRY = RetryPolicy(max_retries=0)
_MAX_ERROR_MESSAGE = 500

_Timeout = Union[float, tuple[Optional[float], Optional[float]]]
_Unset = Literal["unset"]
_UNSET: _Unset = "unset"
_Self = TypeVar("_Self", bound="BaseApiClient")

# "connect": nothing was sent, safe to repeat for any method.
# "exchange": the server may have processed the request.
# "fatal": repeating cannot help, such as a TLS or redirect error.
_FailureKind = Literal["connect", "exchange", "fatal"]


def _classify(exc: Exception, prepared: requests.PreparedRequest) -> _FailureKind:
    """Decide from a send failure whether the request may have been processed.

    ``requests.ConnectionError`` alone is not enough: it covers both a refused
    connection and a server that read the request and then hung up.
    """

    if isinstance(exc, (requests.exceptions.SSLError, requests.exceptions.ProxyError)):
        return "fatal"

    inner = exc.args[0] if exc.args else None
    never_connected = isinstance(exc, requests.exceptions.ConnectTimeout) or (
        isinstance(inner, MaxRetryError) and isinstance(inner.reason, NewConnectionError)
    )
    # After a redirect the failed request is a different object: the original
    # one was already delivered, even though this connection never opened.
    if never_connected and getattr(exc, "request", None) is prepared:
        return "connect"

    if isinstance(
        exc, (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError)
    ):  # ChunkedEncodingError: the connection broke while reading the body.
        return "exchange"
    return "fatal"


def _is_timeout(exc: Exception) -> bool:
    # Requests reports a read timeout inside the body as a plain ConnectionError.
    return isinstance(exc, requests.Timeout) or bool(exc.args and isinstance(exc.args[0], ReadTimeoutError))


def _body_position(body: Any) -> Optional[int]:
    """Return where to rewind a file-like body, or ``None`` if impossible."""

    try:
        if not body.seekable():
            return None
        return int(body.tell())
    except (AttributeError, OSError, ValueError):
        return None


def _origin(url: str) -> tuple[Optional[str], Optional[str], Optional[int]]:
    # parse_url is what Requests uses, so both agree on which host is contacted.
    parsed = parse_url(url)
    default_port = {"http": 80, "https": 443}.get(parsed.scheme or "")
    return parsed.scheme, parsed.host, parsed.port or default_port


def _validate_base_url(base_url: str) -> str:
    try:
        parsed = parse_url(base_url)
    except LocationParseError as error:
        raise ValueError("base_url is not a valid URL") from error
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise ValueError("base_url must be an absolute http:// or https:// URL")
    if parsed.auth is not None:
        raise ValueError("base_url must not contain credentials; pass auth instead")
    if parsed.query is not None or parsed.fragment is not None:
        raise ValueError("base_url must not contain a query string or fragment")
    return base_url.rstrip("/")


class BaseApiClient:
    """Base class for API clients that many threads can share.

    Create one instance per service at startup and share it. Each thread gets
    its own ``requests.Session``, and the client's own settings never change
    after construction. Subclasses must keep it that way: do not store
    per-request data on ``self``.

    Class attributes to override:
        service_name: Short name used in errors and as the logger suffix:
            ``resilient_http_client.<service_name>``.
        request_id_headers: Response headers checked, in order, for the
            server-side request ID.

    Methods to override: :meth:`parse_error_message`, :meth:`parse_retry_after`
    and :meth:`configure_session`.

    Args:
        base_url: Service root, including any context path, such as
            ``https://example.com/jira``.
        auth: Requests authentication, applied to every request.
        headers: Default headers for every request.
        timeout: Default for each attempt: a number, a ``(connect, read)``
            tuple, or ``None`` for no timeout.
        retry_policy: Defaults to ``RetryPolicy()``.
        on_retry: Called with a :class:`RetryEvent` before each wait, for
            metrics or alerts. It runs in the requesting thread; exceptions it
            raises are logged and ignored.
        persist_cookies: Keep cookies set by the server. Off by default: token
            authentication does not need them, and a stale server session can
            otherwise override the token.
    """

    service_name: str = "api"
    request_id_headers: tuple[str, ...] = ("X-Request-Id",)

    def __init__(
        self,
        base_url: str,
        *,
        auth: Optional[AuthBase] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[_Timeout] = (3.0, 20.0),
        retry_policy: Optional[RetryPolicy] = None,
        on_retry: Optional[Callable[[RetryEvent], None]] = None,
        persist_cookies: bool = False,
    ) -> None:
        self._base_url = _validate_base_url(base_url)
        self._auth = auth
        self._headers = dict(headers or {})
        self._timeout = timeout
        self._retry_policy = retry_policy if retry_policy is not None else RetryPolicy()
        self._on_retry = on_retry
        self._persist_cookies = persist_cookies
        self._logger = logging.getLogger(f"{_LOGGER_ROOT}.{self.service_name}")

        self._local = threading.local()
        self._closed = threading.Event()
        self._sessions_lock = threading.Lock()
        # Weak, so the session of a finished thread is released with the thread.
        self._sessions: weakref.WeakSet[requests.Session] = weakref.WeakSet()

        # Report an invalid timeout now instead of on the first request.
        create_session(Retry(0), timeout=timeout).close()

    # Extension points

    def configure_session(self, session: requests.Session) -> None:
        """Adjust a new session, for example ``verify``, ``cert`` or ``proxies``.

        Called once per thread. Do not mount an adapter that has its own
        retries, because they would multiply with this client's retries.
        """

    def parse_error_message(self, response: requests.Response) -> str:
        """Extract the server's error message. The default is the body text."""

        return response.text

    def parse_retry_after(self, response: requests.Response) -> Optional[float]:
        """Return the wait requested by the server in seconds, or ``None``.

        Reads ``Retry-After`` as seconds or an HTTP date and ignores invalid
        values. Override it for services that use another header.
        """

        value = response.headers.get("Retry-After")
        if value is None:
            return None
        try:
            seconds = float(value)
        except ValueError:
            parsed = email.utils.parsedate_tz(value)
            if parsed is None:
                return None
            try:
                seconds = email.utils.mktime_tz(parsed) - time.time()
            except (OverflowError, ValueError):
                return None
        return max(seconds, 0.0) if math.isfinite(seconds) else None

    # Requests

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Any = None,
        json: Any = None,
        data: Any = None,
        files: Any = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Union[_Timeout, _Unset, None] = _UNSET,
        stream: bool = False,
        allow_redirects: Optional[bool] = None,
        retry: Union[bool, RetryPolicy, None] = None,
    ) -> requests.Response:
        """Send a request, retry when it is safe, and return the response.

        Args:
            method: HTTP method.
            path: Path below ``base_url``, with or without a leading slash. An
                absolute URL, such as a pagination link, is accepted only for
                the same scheme, host and port, so credentials cannot leak to
                another server.
            params: Query parameters, as in Requests.
            json: JSON body, as in Requests.
            data: Form or raw body, as in Requests. A generator or another body
                that cannot be rewound disables retries for the call.
            files: Multipart files, as in Requests.
            headers: Extra headers for this request.
            timeout: Overrides the client's timeout for each attempt.
            stream: Do not download the body immediately. The caller must close
                the response, and errors while reading it are not retried.
            allow_redirects: By default only ``GET``, ``HEAD`` and ``OPTIONS``
                follow redirects. Other methods raise :class:`ApiHttpError`,
                because following one usually turns the write into a ``GET``.
            retry: ``None`` applies the client's policy. ``True`` declares this
                call idempotent, whatever its method. ``False`` sends exactly
                one request. A :class:`RetryPolicy` replaces the policy.

        Returns:
            The native ``requests.Response`` with a status below 400.

        Raises:
            ApiHttpError: The final response has an error status.
            ApiTransportError: No usable response was received.
            ValueError: ``path`` is an absolute URL on another origin.
            RuntimeError: The client is closed.
        """

        method = method.upper()
        policy = self._select_policy(retry)
        idempotent = retry is True or method in policy.allowed_methods
        follow_redirects = method in _SAFE_METHODS if allow_redirects is None else allow_redirects

        session = self._get_session()
        # Prepare once: every attempt then sends identical bytes and headers.
        prepared = session.prepare_request(
            requests.Request(
                method, self._build_url(path), params=params, json=json, data=data, files=files, headers=headers
            )
        )
        url = prepared.url or ""
        safe_path = urlsplit(url).path  # Never log or report the query string.
        send_options: dict[str, Any] = {
            **session.merge_environment_settings(url, {}, stream, None, None),
            "timeout": self._timeout if timeout == _UNSET else timeout,
            "allow_redirects": follow_redirects,
        }

        body: Any = prepared.body
        rewind_to = None if isinstance(body, (bytes, bytearray, str)) else _body_position(body)
        replayable = body is None or isinstance(body, (bytes, bytearray, str)) or rewind_to is not None
        max_attempts = 1 + (policy.max_retries if replayable else 0)

        started = time.monotonic()
        attempt = 0
        while True:
            attempt += 1
            response: Optional[requests.Response] = None
            failure: Optional[Exception] = None
            kind: _FailureKind = "fatal"
            retry_after: Optional[float] = None
            try:
                response = session.send(prepared, **send_options)
            except (requests.RequestException, Urllib3HTTPError) as exc:
                failure = exc
                kind = _classify(exc, prepared)
                retryable = kind == "connect" or (kind == "exchange" and idempotent)
                reason = type(exc).__name__
            else:
                status = response.status_code
                self._logger.debug(
                    "%s %s %s -> HTTP %d (attempt %d/%d)",
                    self.service_name,
                    method,
                    safe_path,
                    status,
                    attempt,
                    max_attempts,
                )
                # A caller who sets allow_redirects=False asked for the 3xx.
                if status < 400 and not (allow_redirects is None and response.is_redirect):
                    return response
                retryable = status in policy.always_retry_statuses or (idempotent and status in policy.retry_statuses)
                reason = f"HTTP {status}"
                retry_after = self.parse_retry_after(response)

            delay = policy.compute_delay(attempt, retry_after) if retryable and attempt < max_attempts else None
            elapsed = time.monotonic() - started
            if delay is not None and policy.max_elapsed is not None and elapsed + delay > policy.max_elapsed:
                delay = None

            if delay is not None:
                self._report_retry(
                    RetryEvent(
                        service=self.service_name,
                        method=method,
                        path=safe_path,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        reason=reason,
                        status_code=None if response is None else response.status_code,
                        delay=delay,
                    )
                )
                if response is not None:
                    response.close()  # Return the connection before waiting.
                if not self._wait(delay):
                    if rewind_to is not None:
                        body.seek(rewind_to)
                    continue
                # close() was called during the wait: report the last failure.

            if response is not None:
                raise self._http_error(response, method, safe_path, attempt, retry_after)
            assert failure is not None
            raise self._transport_error(failure, kind, method, safe_path, attempt) from failure

    def request_json(self, method: str, path: str, **kwargs: Any) -> Any:
        """Like :meth:`request`, but return the decoded JSON body.

        An empty body, such as ``204 No Content``, returns ``None``. A body that
        is not JSON raises :class:`ApiDecodeError`.
        """

        response = self.request(method, path, **kwargs)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            method = method.upper()
            safe_path = urlsplit(response.url).path
            content_type = response.headers.get("Content-Type", "unknown content type")
            raise ApiDecodeError(
                f"{self.service_name} {method} {safe_path} returned {content_type} instead of valid JSON",
                response=response,
                request_id=self._request_id(response),
                service=self.service_name,
                method=method,
                path=safe_path,
            ) from exc

    def get(self, path: str, **kwargs: Any) -> requests.Response:
        """Send a ``GET``; see :meth:`request` for the keyword arguments."""

        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> requests.Response:
        """Send a ``POST``; see :meth:`request` for the keyword arguments."""

        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> requests.Response:
        """Send a ``PUT``; see :meth:`request` for the keyword arguments."""

        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> requests.Response:
        """Send a ``PATCH``; see :meth:`request` for the keyword arguments."""

        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> requests.Response:
        """Send a ``DELETE``; see :meth:`request` for the keyword arguments."""

        return self.request("DELETE", path, **kwargs)

    # Lifecycle

    def close(self) -> None:
        """Close the client for every thread. Safe to call more than once.

        Requests in progress finish, retries still waiting stop at once and
        raise their last failure, and new requests raise ``RuntimeError``.
        """

        self._closed.set()
        with self._sessions_lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for session in sessions:
            session.close()

    def __enter__(self: _Self) -> _Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # Internals

    def _get_session(self) -> requests.Session:
        """Return this thread's session, creating it on first use."""

        if self._closed.is_set():
            raise RuntimeError(f"{type(self).__name__} is closed")
        # A forked worker inherits the parent's session but must not use its
        # sockets, so the process ID is part of the identity.
        session: Optional[requests.Session] = getattr(self._local, "session", None)
        if session is not None and self._local.pid == os.getpid():
            return session

        session = create_session(Retry(0, read=False), timeout=self._timeout)
        session.auth = self._auth
        session.headers.update(self._headers)
        if not self._persist_cookies:
            session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        self.configure_session(session)

        with self._sessions_lock:
            if self._closed.is_set():
                session.close()
                raise RuntimeError(f"{type(self).__name__} is closed")
            self._sessions.add(session)
        self._local.session = session
        self._local.pid = os.getpid()
        return session

    def _select_policy(self, retry: Union[bool, RetryPolicy, None]) -> RetryPolicy:
        if retry is False:
            return _NO_RETRY
        if isinstance(retry, RetryPolicy):
            return retry
        if retry is None or retry is True:
            return self._retry_policy
        raise TypeError("retry must be a bool, a RetryPolicy or None")

    def _build_url(self, path: str) -> str:
        # Plain concatenation: urljoin would drop the context path of base_url
        # and let "//host/x" or "https://host/x" replace the host.
        if not path.lower().startswith(("http://", "https://")):
            return f"{self._base_url}/{path.lstrip('/')}"
        try:
            same_origin = _origin(path) == _origin(self._base_url)
        except LocationParseError:
            same_origin = False
        if not same_origin:
            raise ValueError("absolute URLs must have the same scheme, host and port as base_url")
        return path

    def _wait(self, delay: float) -> bool:
        """Sleep before a retry; return ``True`` early if the client closes."""

        return self._closed.wait(delay)

    def _report_retry(self, event: RetryEvent) -> None:
        self._logger.warning(
            "%s %s %s failed (%s), attempt %d/%d, retrying in %.1fs",
            event.service,
            event.method,
            event.path,
            event.reason,
            event.attempt,
            event.max_attempts,
            event.delay,
            # Prefixed names cannot collide with fields set by the application.
            extra={
                "http_service": event.service,
                "http_method": event.method,
                "http_path": event.path,
                "http_status": event.status_code,
                "http_attempt": event.attempt,
                "http_max_attempts": event.max_attempts,
                "http_retry_reason": event.reason,
                "http_retry_delay": event.delay,
            },
        )
        if self._on_retry is not None:
            try:
                self._on_retry(event)
            except Exception:
                self._logger.warning("%s on_retry callback failed", self.service_name, exc_info=True)

    def _request_id(self, response: requests.Response) -> Optional[str]:
        for name in self.request_id_headers:
            value = response.headers.get(name)
            if value:
                return value
        return None

    def _http_error(
        self,
        response: requests.Response,
        method: str,
        path: str,
        attempts: int,
        retry_after: Optional[float],
    ) -> ApiHttpError:
        if response.is_redirect:
            detail = "unexpected redirect; check base_url and authentication"
        else:
            # A surprising body must not hide the HTTP error itself.
            try:
                detail = str(self.parse_error_message(response)).strip()[:_MAX_ERROR_MESSAGE]
            except Exception:
                self._logger.debug("%s error body could not be parsed", self.service_name, exc_info=True)
                detail = ""
        response.close()

        status = response.status_code
        summary = f"{self.service_name} {method} {path} failed with HTTP {status} (attempts: {attempts})"
        return http_error_class(status)(
            f"{summary}: {detail}" if detail else summary,
            response=response,
            error_message=detail,
            request_id=self._request_id(response),
            retry_after=retry_after,
            service=self.service_name,
            method=method,
            path=path,
            attempts=attempts,
        )

    def _transport_error(
        self, failure: Exception, kind: _FailureKind, method: str, path: str, attempts: int
    ) -> ApiTransportError:
        error_class = ApiTransportError
        if _is_timeout(failure):
            error_class = ApiTimeoutError
        elif isinstance(failure, requests.ConnectionError):
            error_class = ApiConnectionError
        # The failure text can contain the query string, so only name its type.
        return error_class(
            f"{self.service_name} {method} {path} failed with {type(failure).__name__} (attempts: {attempts})",
            request_sent=kind != "connect",
            service=self.service_name,
            method=method,
            path=path,
            attempts=attempts,
        )
