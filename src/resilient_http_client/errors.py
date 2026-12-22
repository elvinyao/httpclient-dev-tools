"""Exceptions raised by :class:`resilient_http_client.BaseApiClient`.

::

    ApiClientError
    ├── ApiTransportError        no usable HTTP response
    │   ├── ApiTimeoutError
    │   └── ApiConnectionError
    ├── ApiHttpError             the server answered with an error status
    │   ├── ApiAuthError         401, 403
    │   ├── ApiNotFoundError     404
    │   ├── ApiRateLimitError    429
    │   └── ApiServerError       5xx
    └── ApiDecodeError           a successful response was not valid JSON

The original Requests exception, if any, is available as ``__cause__``.
"""

from __future__ import annotations

from typing import Any, Optional

import requests

__all__ = [
    "ApiAuthError",
    "ApiClientError",
    "ApiConnectionError",
    "ApiDecodeError",
    "ApiHttpError",
    "ApiNotFoundError",
    "ApiRateLimitError",
    "ApiServerError",
    "ApiTimeoutError",
    "ApiTransportError",
]


def _restore(cls: type[ApiClientError], args: tuple[Any, ...], state: dict[str, Any]) -> ApiClientError:
    error = cls.__new__(cls, *args)
    error.__dict__.update(state)
    return error


class ApiClientError(Exception):
    """Base class of every failure reported by an API client.

    Attributes:
        service: ``service_name`` of the client.
        method: HTTP method.
        path: URL path without the query string.
        attempts: Requests sent for this call, or ``None`` if not applicable.
        status_code: HTTP status, or ``None`` when there was no response.
        request_id: Server-side request ID, or ``None`` when not provided.
    """

    status_code: Optional[int] = None
    request_id: Optional[str] = None

    def __init__(self, message: str, *, service: str, method: str, path: str, attempts: Optional[int] = None) -> None:
        super().__init__(message)
        self.service = service
        self.method = method
        self.path = path
        self.attempts = attempts

    def __reduce__(self) -> tuple[Any, ...]:
        # The default calls cls(*args) and fails on the keyword-only arguments,
        # which would break process pools and task queues that pickle errors.
        return _restore, (type(self), self.args, self.__dict__)


class ApiTransportError(ApiClientError):
    """The call failed without a usable HTTP response.

    Attributes:
        request_sent: ``False`` only when the request certainly never reached
            the server, so repeating a write is safe. ``True`` means it may
            have been processed.
    """

    def __init__(self, message: str, *, request_sent: bool, **context: Any) -> None:
        super().__init__(message, **context)
        self.request_sent = request_sent


class ApiTimeoutError(ApiTransportError):
    """Connecting or waiting for data took longer than the timeout."""


class ApiConnectionError(ApiTransportError):
    """The connection failed: DNS, refused, dropped, TLS or proxy."""


class ApiHttpError(ApiClientError):
    """The server answered with an error status.

    Attributes:
        response: The final ``requests.Response``.
        error_message: Message extracted by ``parse_error_message()``.
        retry_after: Wait requested by the server in seconds, or ``None``.
    """

    status_code: int

    def __init__(
        self,
        message: str,
        *,
        response: requests.Response,
        error_message: str = "",
        request_id: Optional[str] = None,
        retry_after: Optional[float] = None,
        **context: Any,
    ) -> None:
        super().__init__(message, **context)
        self.response = response
        self.status_code = response.status_code
        self.error_message = error_message
        self.request_id = request_id
        self.retry_after = retry_after


class ApiAuthError(ApiHttpError):
    """401 or 403: missing, invalid or insufficient credentials."""


class ApiNotFoundError(ApiHttpError):
    """404: the resource does not exist or is hidden from this user."""


class ApiRateLimitError(ApiHttpError):
    """429: the server is rate limiting this client."""


class ApiServerError(ApiHttpError):
    """5xx: the server failed to handle the request."""


class ApiDecodeError(ApiClientError):
    """A successful response did not contain valid JSON, such as a login page.

    Attributes:
        response: The ``requests.Response`` that could not be decoded.
    """

    def __init__(
        self, message: str, *, response: requests.Response, request_id: Optional[str] = None, **context: Any
    ) -> None:
        super().__init__(message, **context)
        self.response = response
        self.status_code = response.status_code
        self.request_id = request_id


def http_error_class(status_code: int) -> type[ApiHttpError]:
    """Return the most specific error class for ``status_code``."""

    if status_code in (401, 403):
        return ApiAuthError
    if status_code == 404:
        return ApiNotFoundError
    if status_code == 429:
        return ApiRateLimitError
    if status_code >= 500:
        return ApiServerError
    return ApiHttpError
