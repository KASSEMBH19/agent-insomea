from __future__ import annotations

import time
from dataclasses import dataclass


@dataclass
class CircuitBreaker:
    fail_threshold: int
    cooldown_seconds: int
    failures: int = 0
    opened_at: float | None = None

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        # cooldown elapsed?
        if (time.time() - self.opened_at) >= self.cooldown_seconds:
            self.opened_at = None
            self.failures = 0
            return True
        return False

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.fail_threshold and self.opened_at is None:
            self.opened_at = time.time()

