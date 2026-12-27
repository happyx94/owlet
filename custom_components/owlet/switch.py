"""Support for Owlet switches."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Any

from aiohttp import ClientError
from pyowletapi.exceptions import OwletError
from pyowletapi.sock import Sock

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Context, Event, HomeAssistant, State, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from .const import DOMAIN
from .coordinator import OwletCoordinator
from .entity import OwletBaseEntity
from .recovery import AwayRequest
from .snooze import (
    AUTO_RETRY_SECONDS,
    FROZEN_READING_SECONDS,
    REPAUSE_AFTER_SECONDS,
    SnoozeRequest,
    WATCH_FREEZE_SECONDS,
    YELLOW_AUTO_SNOOZE_SECONDS,
    alert_snoozed,
    battery_percent,
    critical_battery,
    cry_episode_key,
    now,
    pause_alert_sound,
    quiet_alert,
    quiet_cleared,
    quiet_reason,
    recovery_mode_on,
    yellow_alert,
    yellow_cleared,
    yellow_cry_pause_ready,
    yellow_evidence,
)
from .request import decode_object

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=5)
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class OwletSwitchEntityDescription(SwitchEntityDescription):
    """Describes Owlet switch entity."""

    turn_on_fn: Callable[[Sock], Callable[[bool], Coroutine[Any, Any, None]]]
    turn_off_fn: Callable[[Sock], Callable[[bool], Coroutine[Any, Any, None]]]
    available_during_charging: bool


SWITCHES: tuple[OwletSwitchEntityDescription, ...] = (
    OwletSwitchEntityDescription(
        key="base_station_on",
        translation_key="base_on",
        turn_on_fn=lambda sock: (lambda state: sock.control_base_station(state)),
        turn_off_fn=lambda sock: (lambda state: sock.control_base_station(state)),
        available_during_charging=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Owlet switch based on a config entry."""
    coordinators: OwletCoordinator = hass.data[DOMAIN][config_entry.entry_id].values()

    switches = []
    for coordinator in coordinators:
        switches.extend([OwletBaseSwitch(coordinator, switch) for switch in SWITCHES])
    async_add_entities(switches)


class OwletBaseSwitch(OwletBaseEntity, SwitchEntity):
    """Defines a Owlet switch."""

    entity_description: OwletSwitchEntityDescription

    def __init__(
        self,
        coordinator: OwletCoordinator,
        description: OwletSwitchEntityDescription,
    ) -> None:
        """Initialize owlet switch platform."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{self.sock.serial}-{description.key}"
        self._attr_is_on = False
        self._request: AwayRequest | SnoozeRequest | None = None
        self._away_status: str | None = None
        self._yellow_since: float | None = None
        self._auto_sent_at: float | None = None
        self._auto_task: asyncio.Task | None = None
        self._auto_notified = False
        self._pending_reason: str | None = None
        self._critical_notified = False
        self._critical_pending = False
        self._critical_off_sent_at: float | None = None
        self._auto_pause_reason: str | None = None
        self._auto_pause_confirmed_off = False
        self._cry_pause_sent_at: float | None = None
        self._cry_pause_cry_key: float | None = None
        self._cry_pause_notified = False
        self._cry_pause_pending = False
        self._cry_consumed_key: float | None = None
        self._cry_seen_at: float | None = None
        self._cry_binary_episode: float | None = None
        self._vital_sig: tuple[object, object] | None = None
        self._vital_changed_at: float | None = None

    @property
    def is_on(self) -> bool:
        """Return if switch is on or off."""
        return self.sock.properties.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict[str, str | int]:
        attrs: dict[str, str | int] = {}
        if self._away_status:
            attrs["away_request"] = self._away_status
        if self._auto_pause_reason:
            attrs["auto_pause_reason"] = self._auto_pause_reason
        remaining = self._yellow_remaining()
        if remaining is not None:
            attrs["yellow_auto_snooze_remaining"] = remaining
        return attrs

    def _yellow_remaining(self) -> int | None:
        if self._yellow_since is None:
            return None
        return max(0, int(YELLOW_AUTO_SNOOZE_SECONDS - (now() - self._yellow_since)))

    def _readings_frozen(self) -> bool:
        data = decode_object(
            self.sock.raw_properties.get("REAL_TIME_VITALS", {})
        )
        if data.get("bso") != 1 or data.get("chg") not in (0, None):
            self._vital_sig = None
            self._vital_changed_at = None
            return False
        sig = (data.get("hr"), data.get("ox"))
        current = now()
        if sig != self._vital_sig:
            self._vital_sig = sig
            self._vital_changed_at = current
            return False
        if self._vital_changed_at is None:
            self._vital_changed_at = current
            return False
        hr, ox = sig
        if type(hr) not in (int, float) or type(ox) not in (int, float):
            return False
        if hr == 0 or ox == 0:
            return False
        return current - self._vital_changed_at >= FROZEN_READING_SECONDS

    def _freeze_seconds(self) -> float:
        if self._vital_changed_at is None or self._vital_sig is None:
            return 0
        hr, ox = self._vital_sig
        if type(hr) not in (int, float) or type(ox) not in (int, float):
            return 0
        if hr == 0 or ox == 0:
            return 0
        return max(0.0, now() - self._vital_changed_at)

    def _record_cry_state(
        self, state: State | None, previous: State | None = None
    ) -> None:
        if state is None or state.domain not in ("binary_sensor", "input_boolean"):
            return
        if state.state == "on":
            self._cry_binary_episode = state.last_changed.timestamp()
            self._cry_seen_at = now()
        elif (
            previous is not None
            and previous.state == "on"
            and state.state == "off"
        ):
            self._cry_binary_episode = previous.last_changed.timestamp()
            self._cry_seen_at = now()

    def _current_cry_key(self) -> float | None:
        entity_id = getattr(self.coordinator, "cry_entity", None)
        if not entity_id or self.hass is None:
            return None
        state = self.hass.states.get(entity_id)
        self._record_cry_state(state)
        window = getattr(self.coordinator, "cry_window", 300)
        return cry_episode_key(
            state, self._cry_seen_at, self._cry_binary_episode, window
        )

    def _active_cry_key(self) -> float | None:
        key = self._current_cry_key()
        if key is None:
            return None
        if self._cry_consumed_key is not None and key <= self._cry_consumed_key:
            return None
        return key

    def _clear_auto_pause(self) -> None:
        self._auto_pause_reason = None
        self._auto_pause_confirmed_off = False
        self._cry_pause_sent_at = None
        self._cry_pause_cry_key = None
        self._cry_pause_notified = False
        self._cry_pause_pending = False

    def _sync_auto_pause_state(self, clear_stale: bool = False) -> None:
        if self.sock.properties.get("charging"):
            self._clear_auto_pause()
            return
        if not self.is_on:
            if self._cry_pause_sent_at is not None:
                self._auto_pause_confirmed_off = True
                if self._cry_pause_cry_key is not None:
                    self._cry_consumed_key = max(
                        self._cry_consumed_key or 0.0, self._cry_pause_cry_key
                    )
                self._cry_pause_sent_at = None
                self._cry_pause_cry_key = None
                self._cry_pause_notified = False
                self._cry_pause_pending = False
            return
        if self._auto_pause_confirmed_off:
            self._clear_auto_pause()
            return
        if (
            clear_stale
            and self._auto_pause_reason
            and self._cry_pause_sent_at is not None
            and now() - self._cry_pause_sent_at >= 15
        ):
            self._clear_auto_pause()

    def _watch_closely(self, frozen: bool) -> bool:
        if not self.is_on or self.sock.properties.get("charging"):
            return False
        if quiet_alert(self.coordinator, frozen) or yellow_evidence(
            self.coordinator, frozen
        ):
            return True
        if (
            self._active_cry_key() is not None
            and self.is_on
            and recovery_mode_on(self.coordinator)
        ):
            return True
        data = decode_object(self.sock.raw_properties.get("REAL_TIME_VITALS", {}))
        if data.get("sc") == 0:
            return True
        if data.get("hr") == 0 or data.get("ox") == 0:
            return True
        return self._freeze_seconds() >= WATCH_FREEZE_SECONDS

    @callback
    def _schedule_auto_check(self) -> None:
        if self.hass is None:
            return
        frozen = self._readings_frozen()
        self.coordinator.set_fast_poll(self._watch_closely(frozen))
        if self._auto_task is None or self._auto_task.done():
            self._auto_task = self.hass.async_create_task(
                self.async_auto_snooze(),
                name="owlet_yellow_auto_snooze",
            )

    @callback
    def _handle_cry_state_change(self, event: Event) -> None:
        self._record_cry_state(
            event.data.get("new_state"), event.data.get("old_state")
        )
        self._schedule_auto_check()

    @callback
    def _handle_coordinator_update(self) -> None:
        if not self._request and (self.is_on or self.sock.properties.get("charging")):
            self._away_status = None
        self._sync_auto_pause_state()
        super()._handle_coordinator_update()
        self._schedule_auto_check()

    async def async_auto_snooze(self) -> None:
        """Pause yellow or battery alert sound as soon as a poll reports it."""
        if await self._async_critical_battery_off():
            return
        frozen = self._readings_frozen()
        self.coordinator.set_fast_poll(self._watch_closely(frozen))
        if await self._async_yellow_cry_pause(frozen):
            return
        if yellow_cleared(self.coordinator, frozen):
            self._yellow_since = None
        if quiet_cleared(self.coordinator, frozen):
            self._auto_sent_at = None
            self._auto_notified = False
            self._pending_reason = None
            return
        if not quiet_alert(self.coordinator, frozen):
            return
        current = now()
        yellow = yellow_alert(self.coordinator, frozen)
        if yellow and self._yellow_since is None:
            self._yellow_since = current
        yellow_active = (
            yellow
            and self._yellow_since is not None
            and current - self._yellow_since < YELLOW_AUTO_SNOOZE_SECONDS
        )
        battery = quiet_reason(self.coordinator, frozen) in ("low_battery", "yellow_low_battery")
        if self._request or not (yellow_active or battery):
            return
        if not self._auto_notified:
            self._emit_auto_snooze(quiet_reason(self.coordinator, frozen))
        snoozed = alert_snoozed(self.coordinator) is True
        wait = REPAUSE_AFTER_SECONDS if snoozed else AUTO_RETRY_SECONDS
        if self._auto_sent_at is not None and current - self._auto_sent_at < wait:
            return
        self._auto_sent_at = current
        try:
            await pause_alert_sound(self.coordinator)
        except (OwletError, ClientError, TimeoutError, ValueError, asyncio.CancelledError):
            _LOGGER.warning("Owlet auto-snooze was not confirmed")
        if self.hass is not None:
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED, self._flush_auto_snooze_event
            )
        )
        cry_entity = getattr(self.coordinator, "cry_entity", None)
        if cry_entity:
            self._record_cry_state(self.hass.states.get(cry_entity))
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [cry_entity], self._handle_cry_state_change
                )
            )

    @callback
    def _flush_auto_snooze_event(self, _event: Event) -> None:
        if self._pending_reason and not self._auto_notified:
            self._emit_auto_snooze(self._pending_reason)
        if self._critical_pending and not self._critical_notified:
            self._emit_critical_battery()
        if self._cry_pause_pending and not self._cry_pause_notified:
            self._emit_auto_pause("yellow_cry")

    async def _async_yellow_cry_pause(self, frozen: bool) -> bool:
        """Turn monitoring off with Recovery Mode on for yellow alerts during crying."""
        self._sync_auto_pause_state()
        if self._request:
            return False
        cry_key = self._active_cry_key()
        if cry_key is None or not yellow_cry_pause_ready(self.coordinator, frozen):
            if yellow_cleared(self.coordinator, frozen):
                self._sync_auto_pause_state(clear_stale=True)
                self._cry_pause_notified = False
                self._cry_pause_pending = False
            return False
        self._yellow_since = None
        self._auto_sent_at = None
        self._auto_notified = False
        self._pending_reason = None
        self._auto_pause_reason = "yellow_cry"
        self._auto_pause_confirmed_off = False
        if not self._cry_pause_notified:
            self._emit_auto_pause("yellow_cry")
        current = now()
        if (
            self._cry_pause_sent_at is not None
            and current - self._cry_pause_sent_at < AUTO_RETRY_SECONDS
        ):
            if self.hass is not None:
                self.async_write_ha_state()
            return True
        self._cry_pause_sent_at = current
        self._cry_pause_cry_key = cry_key
        try:
            async with asyncio.timeout(15):
                await self.sock.control_base_station(False)
        except (
            OwletError,
            ClientError,
            TimeoutError,
            ValueError,
            asyncio.CancelledError,
        ):
            _LOGGER.warning("Owlet yellow cry pause was not confirmed")
        if self.hass is not None:
            self.async_write_ha_state()
        return True

    def _emit_auto_pause(self, reason: str) -> None:
        if self.hass is None:
            return
        if not self.hass.is_running:
            self._cry_pause_pending = True
            return
        self._cry_pause_notified = True
        self._cry_pause_pending = False
        self.hass.bus.async_fire(
            "owlet_auto_pause",
            {"entity_id": self.entity_id, "reason": reason},
        )

    async def _async_critical_battery_off(self) -> bool:
        """Turn monitoring off at 2% or lower and notify once."""
        charging = self.sock.properties.get("charging") not in (0, None)
        percent = battery_percent(self.coordinator)
        if charging or (percent is not None and percent > 2):
            self._critical_notified = False
            self._critical_pending = False
            self._critical_off_sent_at = None
            return False
        if not critical_battery(self.coordinator):
            return False
        if not self._critical_notified:
            self._emit_critical_battery()
        current = now()
        if (
            self._critical_off_sent_at is not None
            and current - self._critical_off_sent_at < AUTO_RETRY_SECONDS
        ):
            return True
        self._critical_off_sent_at = current
        try:
            async with asyncio.timeout(15):
                await self.sock.control_base_station(False)
        except (OwletError, ClientError, TimeoutError, ValueError, asyncio.CancelledError):
            _LOGGER.warning("Owlet critical-battery monitoring stop was not confirmed")
        if self.hass is not None:
            self.async_write_ha_state()
        return True

    def _emit_critical_battery(self) -> None:
        if self.hass is None:
            return
        if not self.hass.is_running:
            self._critical_pending = True
            return
        self._critical_notified = True
        self._critical_pending = False
        self.hass.bus.async_fire(
            "owlet_critical_battery",
            {
                "entity_id": self.entity_id,
                "battery": battery_percent(self.coordinator),
            },
        )

    def _emit_auto_snooze(self, reason: str | None) -> None:
        if not reason or self.hass is None:
            return
        if not self.hass.is_running:
            self._pending_reason = reason
            return
        self._auto_notified = True
        self._pending_reason = None
        self.hass.bus.async_fire(
            "owlet_auto_snooze",
            {"entity_id": self.entity_id, "reason": reason},
        )

    async def async_start_away(self) -> None:
        """An explicit action; ordinary switch changes never start Away."""
        if self._request:
            raise ServiceValidationError("An Owlet request is already in progress.")
        self._clear_auto_pause()
        self._request = AwayRequest(self.coordinator)
        self._away_status = "pending"
        try:
            self.async_write_ha_state()
            await self._request.run()
            self._away_status = "confirmed"
        finally:
            self._request = None
            if self._away_status == "pending":
                self._away_status = "unconfirmed"
            if self.hass is not None:
                self.async_write_ha_state()

    async def async_snooze(self, context: Context) -> None:
        """Report the outcome independently of the dashboard call."""
        if self._request:
            raise ServiceValidationError("An Owlet request is already in progress.")
        request = self._request = SnoozeRequest(self.coordinator)
        bus = self.hass.bus
        result = "unconfirmed"
        try:
            await request.run()
            result = "confirmed"
        finally:
            self._request = None
            if request.attempted:
                bus.async_fire(
                    "owlet_snooze_result",
                    {"entity_id": self.entity_id, "result": result},
                    context=context,
                )

    async def async_will_remove_from_hass(self) -> None:
        if self._request:
            self._request.cancel()
        if self._auto_task:
            self._auto_task.cancel()
        await super().async_will_remove_from_hass()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the switch."""
        if self._request:
            self._request.cancel()
        if self._auto_task:
            self._auto_task.cancel()
        self._clear_auto_pause()
        if getattr(self.coordinator, "cry_entity", None):
            current_key = self._current_cry_key()
            self._cry_consumed_key = max(
                self._cry_consumed_key or 0.0,
                current_key or 0.0,
                now(),
            )
        await self.entity_description.turn_on_fn(self.sock)(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the switch."""
        if self._request:
            self._request.cancel()
        if self._auto_task:
            self._auto_task.cancel()
        self._clear_auto_pause()
        await self.entity_description.turn_off_fn(self.sock)(False)
