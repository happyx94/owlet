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
YELLOW_AUTO_SNOOZE_SECONDS = 300
AUTO_RETRY_SECONDS = 8
CRITICAL_BATTERY_PERCENT = 2
_NOT_READY = (
    "Check the child, sock and Dream. Snooze requires fresh data, monitoring on "
    "and only a sock disconnect alert."
)
_YELLOW_FLAGS = ("SOCK_DISCON_ALRT", "SOCK_OFF")
_QUIET_FLAGS = (*_YELLOW_FLAGS, "LOW_BATT_ALRT", "CRIT_BATT_ALRT")
_BLOCKING_ALERTS = (*HEALTH_ALERTS, "CRIT_OX_ALRT", "LOST_POWER_ALRT")
_OPTIONAL_ALERTS = ("CRIT_OX_ALRT", "LOST_POWER_ALRT", "CRIT_BATT_ALRT", "LOW_BATT_ALRT")


def now() -> float:
    """Wall clock used by snooze timing; tests patch ``time.time``."""
    return time.time()


def _vitals(coordinator: OwletCoordinator) -> dict:
    """A sample older than half a snooze cannot establish its status."""
    sock = coordinator.sock
    if sock.version != 3 or not coordinator.last_update_success:
        return {}
    stamp = coordinator.vitals_updated_at
    if stamp is None or not 0 <= now() - stamp.timestamp() <= 30:
        return {}
    data = decode_object(sock.raw_properties["REAL_TIME_VITALS"])
    if type(data.get("chg")) is not int or data["chg"] != 0:
        return {}
    return data


def battery_percent(coordinator: OwletCoordinator) -> float | None:
    """Return a fresh battery percent, or None when it cannot be trusted."""
    data = _vitals(coordinator)
    value = data.get("bat") if data else None
    if type(value) in (int, float) and 0 <= value <= 100:
        return float(value)
    value = coordinator.sock.properties.get("battery_percentage")
    if (
        data
        and type(value) in (int, float)
        and 0 <= value <= 100
    ):
        return float(value)
    return None


def critical_battery(coordinator: OwletCoordinator) -> bool:
    """True when monitoring is on and the sock battery is 2% or lower."""
    data = _vitals(coordinator)
    if type(data.get("bso")) is not int or data["bso"] != 1:
        return False
    percent = battery_percent(coordinator)
    return percent is not None and percent <= CRITICAL_BATTERY_PERCENT


def alert_snoozed(coordinator: OwletCoordinator) -> bool | None:
    """Only an explicit integer from the base establishes snooze state."""
    value = _vitals(coordinator).get("aps")
    return bool(value) if type(value) is int and value in (0, 1) else None


def _raw_flag(coordinator: OwletCoordinator, name: str) -> bool | None:
    """Read an explicit 0/1 alert flag; missing optional flags count as off."""
    raw = coordinator.sock.raw_properties
    if name not in raw:
        return False if name in _OPTIONAL_ALERTS else None
    prop = raw.get(name)
    value = prop.get("value") if isinstance(prop, dict) else None
    if type(value) not in (int, bool) or value not in (0, 1, False, True):
        return None
    return bool(value)


def _fresh_monitor(coordinator: OwletCoordinator) -> dict:
    data = _vitals(coordinator)
    if type(data.get("bso")) is not int or data["bso"] != 1:
        return {}
    if type(data.get("aps")) is not int or data["aps"] not in (0, 1):
        return {}
    if type(data.get("alrt")) is not int or data["alrt"] == 0:
        return {}
    command = coordinator.sock.raw_properties.get("ALRT_PAUSE_CMD")
    if not isinstance(command, dict) or command.get("read_only") is not False:
        return {}
    if any(_raw_flag(coordinator, name) is not False for name in _BLOCKING_ALERTS):
        return {}
    return data


def _any_flag(coordinator: OwletCoordinator, names: tuple[str, ...]) -> bool | None:
    found = False
    for name in names:
        value = _raw_flag(coordinator, name)
        if value is None:
            return None
        found = found or value
    return found


def yellow_alert(coordinator: OwletCoordinator) -> bool:
    """True only for a fresh yellow sock alert with no higher-priority alarm."""
    return bool(_fresh_monitor(coordinator) and _any_flag(coordinator, _YELLOW_FLAGS))


def quiet_alert(coordinator: OwletCoordinator) -> bool:
    """Yellow or battery alerts that auto-snooze may silence."""
    return bool(_fresh_monitor(coordinator) and _any_flag(coordinator, _QUIET_FLAGS))


def quiet_reason(coordinator: OwletCoordinator) -> str | None:
    if not quiet_alert(coordinator):
        return None
    yellow = bool(_any_flag(coordinator, _YELLOW_FLAGS))
    battery = bool(_any_flag(coordinator, ("LOW_BATT_ALRT", "CRIT_BATT_ALRT")))
    if yellow and battery:
        return "yellow_low_battery"
    return "yellow" if yellow else "low_battery"


def yellow_cleared(coordinator: OwletCoordinator) -> bool:
    """Reset the five-minute window only when yellow is definitely gone."""
    return _flags_cleared(coordinator, _YELLOW_FLAGS)


def quiet_cleared(coordinator: OwletCoordinator) -> bool:
    """True when no auto-snoozed alert remains."""
    return _flags_cleared(coordinator, _QUIET_FLAGS)


def _flags_cleared(coordinator: OwletCoordinator, names: tuple[str, ...]) -> bool:
    data = _vitals(coordinator)
    if data and (data.get("chg") not in (0, None) or data.get("bso") == 0):
        return True
    if coordinator.sock.properties.get("charging") not in (0, None):
        return True
    if coordinator.sock.properties.get("base_station_on") == 0:
        return True
    if not data:
        return False
    flags = [_raw_flag(coordinator, name) for name in names]
    return all(flag is False for flag in flags)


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
            sent = int(now())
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


async def pause_alert_sound(coordinator: OwletCoordinator) -> None:
    """Send Dream's native 60-second pause without waiting for another poll."""
    sock = coordinator.sock
    sent = int(now())
    async with asyncio.timeout(15):
        await sock.api.post_command(
            sock.serial,
            "ALRT_PAUSE_CMD",
            {"datapoint": {"metadata": {}, "value": json.dumps({"ts": sent})}},
        )
