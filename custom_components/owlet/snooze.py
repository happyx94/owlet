"""A single Dream Sock snooze, with confirmation from the normal poller."""

from __future__ import annotations

import asyncio
import json
import time

from aiohttp import ClientError
from pyowletapi.exceptions import OwletError

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .coordinator import OwletCoordinator
from .request import HEALTH_ALERTS, ObservedRequest, decode_object

_DISCONNECT_ONLY = 0x10
_NOT_READY = (
    "Check the child, sock and Dream. Snooze requires fresh data, monitoring on "
    "and only a sock disconnect alert."
)


def _vitals(coordinator: OwletCoordinator) -> dict:
    """A sample older than half a snooze cannot establish its status."""
    sock = coordinator.sock
    if sock.version != 3 or not coordinator.last_update_success:
        return {}
    stamp = coordinator.vitals_updated_at
    if stamp is None or not 0 <= time.time() - stamp.timestamp() <= 30:
        return {}
    data = decode_object(sock.raw_properties["REAL_TIME_VITALS"])
    if type(data.get("chg")) is not int or data["chg"] != 0:
        return {}
    return data


def alert_snoozed(coordinator: OwletCoordinator) -> bool | None:
    """Only an explicit integer from the base establishes snooze state."""
    value = _vitals(coordinator).get("aps")
    return bool(value) if type(value) is int and value in (0, 1) else None


def _eligible(coordinator: OwletCoordinator) -> bool:
    data = _vitals(coordinator)
    for key, value in (("bso", 1), ("aps", 0), ("alrt", _DISCONNECT_ONLY)):
        if type(data.get(key)) is not int or data[key] != value:
            return False
    raw = coordinator.sock.raw_properties
    command = raw.get("ALRT_PAUSE_CMD")
    if not isinstance(command, dict) or command.get("read_only") is not False:
        return False
    for name in (*HEALTH_ALERTS, "SOCK_OFF", "SOCK_DISCON_ALRT", "CRIT_OX_ALRT"):
        if name == "CRIT_OX_ALRT" and name not in raw:
            continue
        prop = raw.get(name)
        value = prop.get("value") if isinstance(prop, dict) else None
        if type(value) not in (int, bool) or value != (name == "SOCK_DISCON_ALRT"):
            return False
    return True


class SnoozeRequest(ObservedRequest):
    """Never issue a second command, even if cloud confirmation is lost."""

    unconfirmed = "Snooze unconfirmed. Check the base and Dream now."
    attempted = False

    @callback
    def _observe(self) -> None:
        if not _eligible(self.coordinator) and not (
            self.attempted
            and (self._write_task is None or self._write_task.done())
            and alert_snoozed(self.coordinator) is True
        ):
            self.cancel()
        self._changed.set()

    async def run(self) -> None:
        coordinator = self.coordinator
        sock = coordinator.sock
        if not _eligible(coordinator):
            raise ServiceValidationError(_NOT_READY)
        before = coordinator.vitals_updated_at
        unsubscribe = coordinator.async_add_listener(self._observe)
        try:
            async with asyncio.timeout(15):
                while coordinator.vitals_updated_at <= before:
                    self._changed.clear()
                    await self._changed.wait()
                    if self._cancelled or not _eligible(coordinator):
                        raise ServiceValidationError(_NOT_READY)

            before = coordinator.vitals_updated_at
            sent = int(time.time())
            self.attempted = True
            await self._write(
                sock.api.post_command(
                    sock.serial,
                    "ALRT_PAUSE_CMD",
                    {"datapoint": {"metadata": {}, "value": json.dumps({"ts": sent})}},
                )
            )
            async with asyncio.timeout(15):
                while not self._cancelled:
                    if (
                        alert_snoozed(coordinator) is True
                        and coordinator.vitals_updated_at > before
                        and coordinator.vitals_updated_at.timestamp() >= sent
                    ):
                        return
                    self._changed.clear()
                    await self._changed.wait()
                raise HomeAssistantError(self.unconfirmed)
        except (OwletError, ClientError, TimeoutError, ValueError):
            if not self.attempted:
                raise ServiceValidationError(_NOT_READY) from None
            raise HomeAssistantError(self.unconfirmed) from None
        finally:
            unsubscribe()
