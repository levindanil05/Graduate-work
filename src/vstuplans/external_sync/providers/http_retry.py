from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar('T')
logger = logging.getLogger(__name__)

_RETRYABLE_HTTP = frozenset({429, 500, 502, 503, 504})


def status_code(exc: BaseException) -> int | None:
    for attr in ('status_code', 'code', 'status'):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, 'response', None)
    if response is not None:
        value = getattr(response, 'status_code', None)
        if isinstance(value, int):
            return value
    text = str(exc)
    marker = 'Status code:'
    if marker in text:
        tail = text.split(marker, 1)[1].strip().split()
        if tail and tail[0].isdigit():
            return int(tail[0])
    return None


def is_transient_error(exc: BaseException) -> bool:
    code = status_code(exc)
    if code in _RETRYABLE_HTTP:
        return True
    if code is not None:
        return False
    return isinstance(exc, (TimeoutError, ConnectionError))


def call_with_backoff(
    fn: Callable[[], T],
    *,
    max_attempts: int = 5,
    initial_delay: float = 1.0,
    max_delay: float = 60.0,
    operation: str = '',
    path: str = '',
) -> T:
    delay = initial_delay
    last_exc: BaseException | None = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 — провайдеры бросают разные типы API
            if not is_transient_error(exc) or attempt >= max_attempts - 1:
                raise
            last_exc = exc
            logger.warning(
                'Повтор %s %s, попытка %s из %s: %s',
                operation or 'запроса',
                path,
                attempt + 1,
                max_attempts,
                exc,
            )
            time.sleep(delay)
            delay = min(delay * 2, max_delay)
    if last_exc is not None:
        raise last_exc
    raise RuntimeError('unreachable')
