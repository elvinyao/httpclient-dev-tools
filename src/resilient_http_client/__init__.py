"""Minimal retry session factory for Requests and urllib3.

The package root exposes the native ``urllib3.util.Retry`` class and two thin
factories for building resilient ``requests.Session`` instances::

    from resilient_http_client import Retry, create_retry, create_session
"""

from urllib3.util import Retry

from .client import create_retry, create_session

__all__ = [
    "Retry",
    "create_retry",
    "create_session",
]
