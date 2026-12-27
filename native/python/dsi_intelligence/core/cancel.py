"""Cancellation that ends in a typed outcome. A token is passed down, and whoever holds it can stop the work."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any


class CancelToken:
    """Belongs to one event loop. cancel() is idempotent and keeps the first reason."""

    def __init__(self, parent: CancelToken | None = None) -> None:
        self.reason: Any = None
        self.cancelled = False
        self._callbacks: list[Callable[[], None]] = []
        self._detach: Callable[[], None] = lambda: None
        if parent is not None:
            self._detach = parent.on_cancel(lambda: self.cancel(parent.reason))

    def cancel(self, reason: Any = "cancelled") -> None:
        if self.cancelled:
            return
        self.cancelled, self.reason = True, reason
        callbacks, self._callbacks = self._callbacks, []
        for f in callbacks:
            f()

    def on_cancel(self, f: Callable[[], None]) -> Callable[[], None]:
        """Calls f once, at once when already cancelled. Returns a function that removes it."""
        if self.cancelled:
            f()
            return lambda: None
        self._callbacks.append(f)
        return lambda: self._callbacks.remove(f) if f in self._callbacks else None

    def close(self) -> None:
        """Lets go of the parent, so a long-lived one does not collect finished children."""
        self._detach()


class Cancelled(Exception):
    """The token was cancelled before the work ended. The work itself has been stopped and awaited."""

    def __init__(self, reason: Any) -> None:
        super().__init__(str(reason))
        self.reason = reason


async def guarded[T](work: Awaitable[T], token: CancelToken | None) -> T:
    """Runs work until it ends or the token is cancelled. Then the work is cancelled, awaited, and Cancelled is raised."""
    task = asyncio.ensure_future(work)
    if token is None:
        return await task
    remove = token.on_cancel(task.cancel)
    try:
        return await task
    except asyncio.CancelledError:
        # The caller's own task can be cancelled too. That one has to go on upwards.
        current = asyncio.current_task()
        if token.cancelled and not (current and current.cancelling()):
            raise Cancelled(token.reason) from None
        task.cancel()
        raise
    finally:
        remove()
