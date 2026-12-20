"""Shared cancellation and cloud data checks for supervised Owlet commands."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import json
from typing import Any

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .coordinator import OwletCoordinator

HEALTH_ALERTS = ("HIGH_HR_ALRT", "LOW_HR_ALRT", "HIGH_OX_ALRT", "LOW_OX_ALRT")


def decode_object(prop: dict) -> dict:
    """Decode only JSON objects, never substitute zero for a missing value."""
    try:
        data = json.loads(prop.get("value"))
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class ObservedRequest:
    """Let manual switch actions and entry removal cancel pending work."""

    unconfirmed: str

    def __init__(self, coordinator: OwletCoordinator) -> None:
        self.coordinator = coordinator
        self._changed = asyncio.Event()
        self._cancelled = False
        self._write_task: asyncio.Task | None = None

    @callback
    def cancel(self) -> None:
        """Give ordinary switch control and entry unload priority."""
        self._cancelled = True
        self._changed.set()
        if self._write_task:
            self._write_task.cancel()

    async def _write(self, command: Coroutine[Any, Any, Any]) -> Any:
        """Interrupt even the preliminary APP_ACTIVE round trip on manual resume."""
        self._write_task = asyncio.create_task(command)
        try:
            async with asyncio.timeout(15):
                return await self._write_task
        except asyncio.CancelledError:
            if self._cancelled:
                raise HomeAssistantError(self.unconfirmed) from None
            raise
        finally:
            self._write_task = None
