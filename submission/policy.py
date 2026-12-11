"""Gateway reliability policy — THIS is the file you edit (Parts B and C).

The frozen gateway (vlab/gateway.py) imports this module and calls the hooks
below on every request. The starter version runs, but it is naive on purpose:
no retry, no circuit breaker, no per-tenant limit, no load shedding. Measure
it first (`make baseline`, `make chaos`), then improve one hook at a time and
measure again. Keep every change you can justify with a number.

Rules: standard library only; do not import from vlab/; keep hook signatures.
"""
from __future__ import annotations

import random
import threading
import time

# --------------------------------------------------------------------------
# Tunables. The lab reads these; justify each value in REPORT.md.
# --------------------------------------------------------------------------
CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",          # e.g. "fallback-small"; None = no fallback
    "max_attempts": 3,               # total tries per model (1 = no retry)
    "request_timeout_s": 10.0,       # per provider call
    "max_inflight": 12,              # gateway concurrency cap (C)
    "tenant_rate_per_s": 5.0,        # token-bucket refill per tenant, requests/s (C)
    "tenant_burst": 5,               # token-bucket capacity per tenant (C)
    "breaker_failure_threshold": 5,  # consecutive failures that open the breaker (B)
    "breaker_reset_s": 2.0,          # how long the breaker stays open (B)
}


# --------------------------------------------------------------------------
# B1 · Retry with backoff
# --------------------------------------------------------------------------
def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Exponential backoff with full jitter and Retry-After support."""
    base = 0.1
    cap = 0.5
    
    exponential = min(cap, base * (2 ** max(0, attempt - 1)))
    jitter = rng.uniform(0.0, exponential)
    if retry_after_s is not None:
        return max(jitter, retry_after_s)

    return jitter

def is_retryable(status: int) -> bool:
    """Retry only transient provider failures."""
    return status in (408, 429, 500, 502, 503, 504)


# --------------------------------------------------------------------------
# B2 · Circuit breaker (one instance per model)
# --------------------------------------------------------------------------
class CircuitBreaker:

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = max(1, int(failure_threshold))
        self.reset_s = max(0.0, float(reset_s))
        self.state = "closed"
        self.failure_count = 0
        self.opened_at = 0.0
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self.state == "closed":
                return True

            if self.state == "open":
                if time.monotonic() - self.opened_at >= self.reset_s:
                    self.state = "half_open"
                    return True
                return False

            # Chỉ cho phép một probe khi half-open.
            return False

    def record(self, success: bool) -> None:
        with self._lock:
            if success:
                self.failure_count = 0
                self.state = "closed"
                return

            self.failure_count += 1

            if self.state == "half_open" or self.failure_count >= self.failure_threshold:
                self.state = "open"
                self.opened_at = time.monotonic()



# --------------------------------------------------------------------------
# C1 · Per-tenant token bucket
# --------------------------------------------------------------------------
class TokenBucket:
    """Thread-safe requests-per-second token bucket for one tenant."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = max(0.0, float(rate_per_s))
        self.burst = max(1, int(burst))

        # Bucket bắt đầu với đầy token.
        self.tokens = float(self.burst)
        self.updated_at = time.monotonic()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            current = time.monotonic()
            elapsed = max(0.0, current - self.updated_at)

            # Refill token theo thời gian, không vượt quá burst.
            self.tokens = min(
                float(self.burst),
                self.tokens + elapsed * self.rate_per_s
            )
            self.updated_at = current

            # Mỗi request tiêu thụ một token.
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True

            return False

# --------------------------------------------------------------------------
# C2 · Admission control / load shedding
# --------------------------------------------------------------------------

def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Reject requests early when concurrency or latency is too high."""
    # Không nhận thêm request nếu gateway đã đạt giới hạn concurrency.
    if inflight >= CONFIG["max_inflight"]:
        return True
    # Shed khi latency gần đây đã vượt mục tiêu SLO.
    if recent_p95_ttft_ms is not None and recent_p95_ttft_ms > 800.0:
        return True
    return False



def now() -> float:
    return time.monotonic()
