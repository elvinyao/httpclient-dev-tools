"""Immutable retry settings for :class:`resilient_http_client.BaseApiClient`.

``RetryPolicy`` is separate from ``create_retry()``: urllib3 never waits before
the first retry, so a native ``Retry`` cannot express a 2s, 4s, 8s sequence.
"""

from __future__ import annotations

import math
import random
from collections.abc import Collection
from dataclasses import dataclass
from typing import Optional

__all__ = ["RetryEvent", "RetryPolicy"]


def _require_number(value: object, *, name: str, minimum: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"{name} must be finite and at least {minimum:g}")


def _normalize_statuses(value: Collection[int], *, name: str) -> frozenset[int]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Collection):
        raise TypeError(f"{name} must be a collection of status codes")
    if any(isinstance(status, bool) or not isinstance(status, int) for status in value):
        raise TypeError(f"{name} must contain only integers")
    return frozenset(value)


@dataclass(frozen=True)
class RetryPolicy:
    """When to retry and how long to wait. Safe to share between threads.

    Attributes:
        max_retries: Retries after the first attempt; ``3`` sends at most four
            requests and ``0`` disables retries.
        allowed_methods: Methods treated as idempotent. Only these retry on
            ``retry_statuses`` and on failures after the request was sent.
            Failures before anything was sent are retried for every method.
        retry_statuses: Statuses retried for ``allowed_methods``.
        always_retry_statuses: Statuses retried for *every* method, including
            ``POST``. Only add a status that guarantees the server did not
            process the request, typically ``429``. Empty by default.
        base_delay: Seconds to wait before the first retry.
        multiplier: Growth factor per retry; the defaults wait 2s, 4s, 8s.
        max_delay: Upper bound in seconds for the exponential part.
        jitter: Random extra seconds between ``0`` and this value, added to
            every wait. ``0`` gives exact delays.
        retry_after_max: Longest ``Retry-After`` in seconds worth waiting for.
            If the server asks for more, the call fails at once and the error
            carries ``retry_after``, instead of retrying too early.
        max_elapsed: Do not start a retry that would begin later than this many
            seconds after the call started. It never interrupts an attempt in
            progress. ``None`` removes the limit.
    """

    max_retries: int = 3
    allowed_methods: Collection[str] = frozenset({"GET", "HEAD", "OPTIONS"})
    retry_statuses: Collection[int] = frozenset({429, 500, 502, 503, 504})
    always_retry_statuses: Collection[int] = frozenset()
    base_delay: float = 2.0
    multiplier: float = 2.0
    max_delay: float = 30.0
    jitter: float = 0.5
    retry_after_max: float = 60.0
    max_elapsed: Optional[float] = 120.0

    def __post_init__(self) -> None:
        if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int):
            raise TypeError("max_retries must be an integer")
        if self.max_retries < 0:
            raise ValueError("max_retries must be at least 0")
        if isinstance(self.allowed_methods, (str, bytes, bytearray)):
            raise TypeError("allowed_methods must be a collection of method names, not a single string or bytes")

        _require_number(self.base_delay, name="base_delay", minimum=0)
        _require_number(self.multiplier, name="multiplier", minimum=1)
        _require_number(self.max_delay, name="max_delay", minimum=0)
        _require_number(self.jitter, name="jitter", minimum=0)
        _require_number(self.retry_after_max, name="retry_after_max", minimum=0)
        if self.max_elapsed is not None:
            _require_number(self.max_elapsed, name="max_elapsed", minimum=0)

        # Copy caller-owned collections so later changes cannot affect the policy.
        set_field = object.__setattr__
        set_field(self, "allowed_methods", frozenset(method.upper() for method in self.allowed_methods))
        set_field(self, "retry_statuses", _normalize_statuses(self.retry_statuses, name="retry_statuses"))
        set_field(
            self,
            "always_retry_statuses",
            _normalize_statuses(self.always_retry_statuses, name="always_retry_statuses"),
        )

    def compute_delay(self, retry_number: int, retry_after: Optional[float] = None) -> Optional[float]:
        """Return the wait in seconds before retry ``retry_number`` (from 1).

        ``retry_after`` is a minimum: the longer of it and the exponential
        delay wins. Returns ``None`` when it exceeds ``retry_after_max``, which
        means the call should fail now.
        """

        if retry_after is not None and retry_after > self.retry_after_max:
            return None
        try:
            delay = min(self.base_delay * self.multiplier ** (retry_number - 1), self.max_delay)
        except OverflowError:
            delay = self.max_delay
        if retry_after is not None:
            delay = max(delay, retry_after)
        return delay + random.uniform(0, self.jitter)


@dataclass(frozen=True)
class RetryEvent:
    """One scheduled retry, passed to the ``on_retry`` callback.

    Attributes:
        service: ``service_name`` of the client.
        method: HTTP method.
        path: URL path without the query string.
        attempt: Number of the attempt that just failed, from 1.
        max_attempts: Most attempts this call may make.
        reason: ``"HTTP 503"`` or the exception class name.
        status_code: Status of the failed attempt, or ``None`` without one.
        delay: Seconds until the next attempt.
    """

    service: str
    method: str
    path: str
    attempt: int
    max_attempts: int
    reason: str
    status_code: Optional[int]
    delay: float
