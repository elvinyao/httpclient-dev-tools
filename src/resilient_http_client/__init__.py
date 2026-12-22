"""Resilient building blocks for synchronous Requests applications.

Two independent layers are available:

- :class:`BaseApiClient` with :class:`RetryPolicy`: a thread-safe base class for
  REST API clients with retries, logging and structured errors.
- :func:`create_retry` and :func:`create_session`: thin factories for a native
  ``requests.Session`` with a native ``urllib3.util.Retry``.
"""

import logging

from urllib3.util import Retry

from .api_client import BaseApiClient
from .client import create_retry, create_session
from .errors import (
    ApiAuthError,
    ApiClientError,
    ApiConnectionError,
    ApiDecodeError,
    ApiHttpError,
    ApiNotFoundError,
    ApiRateLimitError,
    ApiServerError,
    ApiTimeoutError,
    ApiTransportError,
)
from .policy import RetryEvent, RetryPolicy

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
    "BaseApiClient",
    "Retry",
    "RetryEvent",
    "RetryPolicy",
    "create_retry",
    "create_session",
]

# The application decides where log records go.
logging.getLogger(__name__).addHandler(logging.NullHandler())
