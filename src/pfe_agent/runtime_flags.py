"""
Runtime (in-memory) feature flags.

These flags are meant for operator controls (admin UI) and affect background tasks
running in the same Python process.
"""

from __future__ import annotations

import threading

_LOCK = threading.Lock()
_SAFE_MODE_GMAIL = False


def get_safe_mode_gmail() -> bool:
    with _LOCK:
        return bool(_SAFE_MODE_GMAIL)


def set_safe_mode_gmail(enabled: bool) -> None:
    global _SAFE_MODE_GMAIL
    with _LOCK:
        _SAFE_MODE_GMAIL = bool(enabled)

