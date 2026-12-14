from contextlib import suppress
from contextvars import ContextVar
from typing import Any, cast
from uuid import uuid4

from flask import request
from structlog.stdlib import BoundLogger, get_logger

_process_id_ctx: ContextVar[str | None] = ContextVar("process_id", default=None)


class LoggerProxy:
    """Proxy that automatically uses request-bound logger when available."""

    def __getattr__(self, name: str) -> Any:
        return getattr(_get_maestro_logger(), name)


log = cast(BoundLogger, LoggerProxy())


def build_process_id(prefix: str) -> str:
    id = str(uuid4())[:8]
    return f"{prefix}-{id}"


def get_process_id() -> str | None:
    """Get the current request ID from Flask request or context variable."""
    with suppress(RuntimeError):
        request_id: str | None = getattr(request, "id", None)
        if request_id is not None:
            return request_id

    return _process_id_ctx.get()


def set_process_id(process_id: str) -> None:
    """Set request ID in context variable for use in background threads."""
    _process_id_ctx.set(process_id)


def _get_maestro_logger() -> BoundLogger:
    try:
        logger: BoundLogger | None = getattr(request, "logger", None)
        if logger is None:
            request_id = build_process_id("webhook")
            logger = get_logger().bind(process_id=request_id)
            request.id = request_id  # ty: ignore[missing-attribute]
            request.logger = logger  # ty: ignore[missing-attribute]
        return logger

    except RuntimeError:
        process_id = _process_id_ctx.get()
        return get_logger().bind(process_id=process_id)
