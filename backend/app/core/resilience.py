import time
from typing import Callable, Optional


class CircuitOpenError(RuntimeError):
    pass


class CircuitBreaker:
    """Small single-process circuit breaker for upstream providers."""

    def __init__(self, name: str, failure_threshold: int = 5, reset_seconds: float = 30,
                 clock: Callable[[], float] = time.monotonic):
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_seconds = reset_seconds
        self._clock = clock
        self._failures = 0
        self._opened_until: Optional[float] = None
        self._half_open_in_flight = False

    @property
    def state(self) -> str:
        if self._opened_until is None:
            return "closed"
        return "open" if self._clock() < self._opened_until else "half_open"

    def before_call(self) -> None:
        if self._opened_until is None:
            return
        now = self._clock()
        if now < self._opened_until:
            raise CircuitOpenError(f"{self.name} circuit is open")
        if self._half_open_in_flight:
            raise CircuitOpenError(f"{self.name} circuit is recovering")
        self._half_open_in_flight = True

    def record_success(self) -> None:
        self._failures = 0
        self._opened_until = None
        self._half_open_in_flight = False

    def record_failure(self) -> None:
        self._half_open_in_flight = False
        if self._opened_until is not None:
            self._opened_until = self._clock() + self.reset_seconds
            return
        self._failures += 1
        if self._failures >= self.failure_threshold:
            self._opened_until = self._clock() + self.reset_seconds
