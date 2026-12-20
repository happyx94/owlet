"""One supervised Away request, observed through the ordinary Owlet poller."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from datetime import datetime, timezone
import json
import time
from typing import Any

from aiohttp import ClientError
from pyowletapi.exceptions import OwletError

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .coordinator import OwletCoordinator

_HEALTH_ALERTS = ("HIGH_HR_ALRT", "LOW_HR_ALRT", "HIGH_OX_ALRT", "LOW_OX_ALRT")
_UNCONFIRMED = (
    "Away not confirmed. Monitoring may be off. Check the base and "
    "Dream → Sock Control Hub → Recovery Mode. Resume manually on return."
)


def _object(prop: dict) -> dict:
    """Decode only JSON objects, never substitute zero for a missing value."""
    try:
        data = json.loads(prop.get("value"))
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def recovery_mode(coordinator: OwletCoordinator) -> bool | None:
    """Read an explicit, current Dream Recovery Mode status."""
    sock = coordinator.sock
    if (
        sock.version != 3
        or not coordinator.last_update_success
        or sock.properties.get("charging") != 0
        or not coordinator.vitals_fresh
    ):
        return None
    value = _object(sock.raw_properties["REAL_TIME_VITALS"]).get("mrs")
    return bool(value) if type(value) is int and value in (0, 1) else None


def away_blocker(coordinator: OwletCoordinator) -> str | None:
    """Explain why we cannot proceed without exposing the raw cloud response."""
    sock = coordinator.sock
    props = sock.properties
    request = sock.raw_properties.get("APP_CMD_REQUEST")
    if recovery_mode(coordinator) is None or props.get("base_station_on") not in (0, 1):
        return "status"
    if (
        not isinstance(request, dict)
        or request.get("read_only") is not False
        or not isinstance(sock.raw_properties.get("APP_CMD_RESPONSE"), dict)
    ):
        return "unsupported"

    def clear(name: str) -> bool:
        """Check raw values because pyowletapi normalizes null to False."""
        prop = sock.raw_properties.get(name)
        return isinstance(prop, dict) and prop.get("value") == 0

    if not clear("SOCK_DISCON_ALRT") or not clear("SOCK_OFF"):
        return "connection"
    if (
        not all(clear(name) for name in _HEALTH_ALERTS)
        or ("CRIT_OX_ALRT" in sock.raw_properties and not clear("CRIT_OX_ALRT"))
        or props.get("alerts_mask") != 0
    ):
        return "alerts"
    return None


def _acknowledged(prop: dict, sent: int) -> bool:
    response = _object(prop)
    if (
        response.get("cmd") != "mon_recovery"
        or type(response.get("ts")) is not int
        or response["ts"] != sent
    ):
        return False
    try:
        updated = datetime.fromisoformat(prop["data_updated_at"])
    except (KeyError, TypeError, ValueError):
        return False
    return (
        updated.tzinfo is not None
        and sent <= updated.timestamp() <= datetime.now(timezone.utc).timestamp()
    )


class AwayRequest:
    """Never retry writes or keep a background policy after the user action."""

    def __init__(self, coordinator: OwletCoordinator) -> None:
        self.coordinator = coordinator
        self._changed = asyncio.Event()
        self._cancelled = False
        self._observed_off = False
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
                raise HomeAssistantError(_UNCONFIRMED) from None
            raise
        finally:
            self._write_task = None

    @callback
    def _observe(self) -> None:
        """Latch a restart even if it happens during a cloud write."""
        if away_blocker(self.coordinator):
            self.cancel()
        elif self.coordinator.sock.properties["base_station_on"] == 0:
            self._observed_off = True
        elif self._observed_off:
            self.cancel()
        self._changed.set()

    async def _wait(self, condition: Callable[[], bool], seconds: int) -> None:
        async with asyncio.timeout(seconds):
            while True:
                if self._cancelled or away_blocker(self.coordinator):
                    raise HomeAssistantError(_UNCONFIRMED)
                if condition():
                    return
                self._changed.clear()
                await self._changed.wait()

    async def run(self) -> None:
        """Check the next poll, pause, then disable recovery for this session."""
        coordinator = self.coordinator
        sock = coordinator.sock
        if away_blocker(coordinator) or not sock.properties["base_station_on"]:
            raise ServiceValidationError(
                "Away requires monitoring on, a connected sock, no alerts and fresh "
                "Recovery Mode data. Check Dream before moving away."
            )

        unsubscribe = coordinator.async_add_listener(self._observe)
        try:
            async with asyncio.timeout(20):
                await self._changed.wait()
            if self._cancelled or self._observed_off or away_blocker(coordinator):
                raise ServiceValidationError("Owlet status changed. Check Dream.")

            before = coordinator.vitals_updated_at
            pause_ts = int(time.time())
            if not await self._write(sock.control_base_station(False)):
                raise HomeAssistantError(_UNCONFIRMED)
            await self._wait(
                lambda: self._observed_off
                and coordinator.vitals_updated_at > before
                and coordinator.vitals_updated_at.timestamp() >= pause_ts,
                30,
            )
            if recovery_mode(coordinator) is False:
                return

            before = coordinator.vitals_updated_at
            sent = int(time.time())
            previous = sock.raw_properties["APP_CMD_RESPONSE"]
            if _object(previous).get("ts") == sent:
                raise HomeAssistantError(_UNCONFIRMED)
            command = {"cmd": "mon_recovery", "state": "off", "ts": sent}
            await self._write(
                sock.api.post_command(
                    sock.serial,
                    "APP_CMD_REQUEST",
                    {"datapoint": {"metadata": {}, "value": json.dumps(command)}},
                )
            )
            await self._wait(
                lambda: _acknowledged(sock.raw_properties["APP_CMD_RESPONSE"], sent),
                60,
            )
            await self._wait(
                lambda: coordinator.vitals_updated_at > before
                and coordinator.vitals_updated_at.timestamp() >= sent
                and recovery_mode(coordinator) is False,
                10,
            )
        except (OwletError, ClientError, TimeoutError, ValueError):
            raise HomeAssistantError(_UNCONFIRMED) from None
        finally:
            unsubscribe()
