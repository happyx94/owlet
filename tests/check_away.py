"""Offline Away and snooze regressions with real HA, Sock and OwletAPI serialization."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Context, CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers.entity_platform import DATA_DOMAIN_PLATFORM_ENTITIES
from pyowletapi.api import OwletAPI
from pyowletapi.exceptions import OwletConnectionError
from pyowletapi.sock import Sock
import voluptuous as vol

from custom_components.owlet import async_setup
from custom_components.owlet.binary_sensor import OwletRecoverySensor, OwletSnoozeSensor
from custom_components.owlet.coordinator import OwletCoordinator
from custom_components.owlet.switch import OwletBaseSwitch, SWITCHES


def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class OfflineAPI(OwletAPI):
    def __init__(self):
        self._tokens_changed = False
        self.writes = []
        self.controls = asyncio.Queue()
        self.error = None
        self.props = {}
        self.vitals = {"bso": 1, "mrs": 1, "chg": 0, "alrt": 0}
        for key in ("HIGH_HR_ALRT", "LOW_HR_ALRT", "HIGH_OX_ALRT", "LOW_OX_ALRT",
                    "SOCK_DISCON_ALRT", "SOCK_OFF"):
            self.props[key] = {"value": 0}
        self.props["oem_sock_version"] = {"value": '{"rev":5}'}
        self.props["APP_CMD_REQUEST"] = {"read_only": False}
        self.props["APP_CMD_RESPONSE"] = {"value": ""}

    async def request(self, method, url, data=None):
        assert url.startswith("/dsns/offline-test/")
        if method == "GET":
            return [{"property": {"name": k, **p}} for k, p in self.props.items()]
        assert method == "POST"
        name = url.split("/")[-2]
        if name != "APP_ACTIVE":
            assert data["datapoint"]["metadata"] == {}
            command = (name, json.loads(data["datapoint"]["value"]))
            self.writes.append(command)
            self.controls.put_nowait(command)
            if self.error == name:
                raise OwletConnectionError("private response")
        return {"posted": True}


class CommandChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hass = HomeAssistant(directory.name)
        self.hass.state = CoreState.running
        self.hass.auth = Mock()
        self.user = Mock(is_admin=False)
        self.user.permissions.check_entity.return_value = True
        self.hass.auth.async_get_user = AsyncMock(return_value=self.user)
        self.api = OfflineAPI()
        self.sock = Sock(self.api, {"dsn": "offline-test"})
        self.coordinator = OwletCoordinator(self.hass, self.sock, 5, Mock())
        self.addAsyncCleanup(self.coordinator.async_shutdown)
        self.switch = OwletBaseSwitch(self.coordinator, SWITCHES[0])
        self.switch.entity_id = "switch.test_base"
        self.switch.hass = self.hass
        self.switch.async_write_ha_state = Mock()
        self.sensor = OwletRecoverySensor(self.coordinator)
        self.hass.data[DATA_DOMAIN_PLATFORM_ENTITIES] = {
            ("switch", "owlet"): {self.switch.entity_id: self.switch}
        }
        await async_setup(self.hass, {})
        self.ts = int(datetime.now(timezone.utc).timestamp()) - 10
        now = self.enterContext(patch("custom_components.owlet.recovery.time"))
        now.time.return_value = self.ts
        await self.poll(-1)

    async def poll(self, offset, **changes):
        self.api.vitals.update(changes)
        self.api.props["REAL_TIME_VITALS"] = {
            "value": json.dumps(self.api.vitals),
            "data_updated_at": stamp(self.ts + offset),
        }
        await self.sock.update_properties()
        self.coordinator.async_update_listeners()

    def ack(self, cmd="mon_recovery", delta=0, updated=1):
        self.api.props["APP_CMD_RESPONSE"] = {
            "value": json.dumps({"cmd": cmd, "ts": self.ts + delta}),
            "data_updated_at": stamp(self.ts + updated),
        }

    async def service(self, context=None, **data):
        target = {"entity_id": data.pop("entity_id", self.switch.entity_id)}
        return await self.hass.services.async_call(
            "owlet", "start_away",
            {"confirm_stop_alerts": True, **data}, target=target,
            blocking=True, context=context or Context(user_id="parent"),
        )

    async def start(self):
        task = asyncio.create_task(self.service())
        async with asyncio.timeout(1):
            while not self.coordinator._listeners:
                if task.done():
                    await task
                await asyncio.sleep(0)
        return task

    async def control(self):
        async with asyncio.timeout(1):
            return await self.api.controls.get()

    async def pause(self):
        task = await self.start()
        self.assertFalse(self.api.writes)
        await self.poll(-1)
        name, command = await self.control()
        self.assertEqual((name, command["val"]), ("BASE_STATION_ON_CMD", "false"))
        return task

    async def disable(self):
        task = await self.pause()
        await self.poll(0, bso=0)
        self.assertEqual(await self.control(), (
            "APP_CMD_REQUEST", {"cmd": "mon_recovery", "state": "off", "ts": self.ts}
        ))
        self.assertEqual(self.switch.extra_state_attributes["away_request"], "pending")
        return task


class AwayChecks(CommandChecks):
    async def test_sensor_only_trusts_explicit_current_integer(self):
        self.assertTrue(self.sensor.is_on)
        await self.poll(0, mrs=0)
        self.assertFalse(self.sensor.is_on)
        self.assertTrue(self.sensor.available)
        for value in (None, True, False, -1, 2, 0.0, "0", {}):
            await self.poll(0, mrs=value)
            self.assertIsNone(self.sensor.is_on)
            self.assertFalse(self.sensor.available)
        del self.api.vitals["mrs"]
        await self.poll(0)
        self.assertFalse(self.sensor.available)
        for offset in (-121, 120):
            await self.poll(offset, mrs=0)
            self.assertFalse(self.sensor.available)
        await self.poll(0, chg=2)
        self.assertFalse(self.sensor.available)
        await self.poll(0, chg=0)
        self.coordinator.last_update_success = False
        self.assertFalse(self.sensor.available)
        self.coordinator.last_update_success = True
        self.sock.raw_properties["REAL_TIME_VITALS"]["value"] = "{"
        self.assertFalse(self.sensor.available)

    async def test_explicit_single_target_and_permission_required(self):
        for target in ("all", ["switch.test_base", "switch.different"]):
            with self.assertRaises(ServiceValidationError):
                await self.service(entity_id=target)
        for context in (Context(), Context(user_id="parent", parent_id="automation")):
            with self.assertRaises(ServiceValidationError):
                await self.service(context)
        for confirmation in (False, "true", 1):
            with self.assertRaises(vol.Invalid):
                await self.service(confirm_stop_alerts=confirmation)
        self.user.permissions.check_entity.return_value = False
        with self.assertRaises(Unauthorized):
            await self.service()
        self.assertFalse(self.api.writes)

    async def test_bad_inputs_do_not_pause(self):
        for name in ("HIGH_HR_ALRT", "LOW_HR_ALRT", "HIGH_OX_ALRT", "LOW_OX_ALRT",
                     "CRIT_OX_ALRT", "SOCK_OFF", "SOCK_DISCON_ALRT"):
            with patch.dict(self.api.props, {name: {"value": 1}}):
                await self.poll(0)
                with self.assertRaises(ServiceValidationError):
                    await self.switch.async_start_away()
        for changes in ({"alrt": 1}, {"chg": 1}, {"mrs": None}, {"bso": 0}):
            with patch.dict(self.api.vitals, changes):
                await self.poll(0)
                with self.assertRaises(ServiceValidationError):
                    await self.switch.async_start_away()
        for key in ("APP_CMD_REQUEST", "APP_CMD_RESPONSE", "LOW_OX_ALRT"):
            with patch.dict(self.api.props):
                self.api.props.pop(key)
                await self.poll(0)
                with self.assertRaises(ServiceValidationError):
                    await self.switch.async_start_away()
        await self.poll(-121)
        with self.assertRaises(ServiceValidationError):
            await self.switch.async_start_away()
        self.assertFalse(self.api.writes)

    async def test_no_write_if_status_changed_during_preflight(self):
        task = await self.start()
        await self.poll(0, bso=0)
        with self.assertRaises(ServiceValidationError):
            await task
        self.assertFalse(self.api.writes)

    async def test_null_cloud_flags_are_not_all_clear(self):
        for flag, reason in (("HIGH_HR_ALRT", "alerts"), ("SOCK_OFF", "connection")):
            with patch.dict(self.api.props, {flag: {"value": None}}):
                await self.poll(0)
                self.assertEqual(self.sensor.extra_state_attributes["away_blocked_by"], reason)
                with self.assertRaises(ServiceValidationError):
                    await self.service()
        self.assertFalse(self.api.writes)

    async def test_ack_and_newer_readback_both_required(self):
        task = await self.disable()
        self.assertTrue(self.sensor.is_on)
        self.ack()
        await self.poll(0, mrs=0)
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        await self.poll(1)
        await task
        self.assertEqual(self.switch.extra_state_attributes["away_request"], "confirmed")
        self.assertFalse(self.sensor.is_on)
        self.assertEqual(len(self.api.writes), 2)
        self.assertFalse(self.coordinator._listeners)

    async def test_wrong_old_or_future_response_not_success(self):
        task = await self.disable()
        for args in ({"cmd": "other"}, {"delta": -1}, {"updated": -1}, {"updated": 60}):
            self.ack(**args)
            await self.poll(1, mrs=0)
            await asyncio.sleep(0)
            self.assertFalse(task.done())
        self.ack()
        await self.poll(2)
        await task
        self.assertEqual(len(self.api.writes), 2)

    async def test_pause_needs_new_sample_and_already_off_skips_command(self):
        task = await self.pause()
        await self.poll(-1, bso=0)
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        self.assertEqual(len(self.api.writes), 1)
        await self.poll(0, mrs=0)
        await task
        self.assertEqual(len(self.api.writes), 1)

    async def test_resumed_by_another_caregiver(self):
        task = await self.pause()
        await self.poll(0, bso=0)
        await self.poll(1, bso=1)
        await self.poll(2, bso=0)
        with self.assertRaises(HomeAssistantError):
            await task
        self.assertEqual(len(self.api.writes), 1)

    async def test_resume_always_available_and_cancels_duplicate(self):
        task = await self.pause()
        with self.assertRaises(ServiceValidationError):
            await self.service()
        await self.switch.async_turn_on()
        await self.poll(0, bso=0)
        with self.assertRaises(HomeAssistantError):
            await task
        self.assertEqual([c["val"] for _, c in self.api.writes], ["false", "true"])

    async def test_alert_after_pause_aborts(self):
        task = await self.pause()
        self.api.props["LOW_OX_ALRT"]["value"] = 1
        await self.poll(0, bso=0)
        with self.assertRaises(HomeAssistantError):
            await task
        self.assertEqual(len(self.api.writes), 1)

    async def test_resume_during_cloud_activation_prevents_delayed_pause(self):
        task = await self.start()
        activating = asyncio.Event()

        async def delayed_activation(device):
            activating.set()
            await asyncio.Event().wait()

        with patch.object(self.api, "activate", delayed_activation):
            self.coordinator.async_update_listeners()
            async with asyncio.timeout(1):
                await activating.wait()
        await self.switch.async_turn_on()
        with self.assertRaises(HomeAssistantError):
            await task
        self.assertEqual([command["val"] for _, command in self.api.writes], ["true"])

    async def test_unload_aborts_pending_request(self):
        task = await self.pause()
        await self.switch.async_will_remove_from_hass()
        await self.poll(0, bso=0)
        with self.assertRaises(HomeAssistantError):
            await task
        self.assertEqual(len(self.api.writes), 1)
        self.assertFalse(self.coordinator._listeners)

    async def test_transport_failure_is_sanitized_without_retry(self):
        self.api.error = "APP_CMD_REQUEST"
        task = await self.pause()
        await self.poll(0, bso=0)
        with self.assertRaisesRegex(HomeAssistantError, "Check the base"):
            await task
        self.assertEqual(len(self.api.writes), 2)
        self.assertEqual(self.switch.extra_state_attributes["away_request"], "unconfirmed")
        self.assertFalse(self.coordinator._listeners)

    async def test_timeout_never_retries_or_reports_success(self):
        timeout = asyncio.timeout
        with patch("custom_components.owlet.recovery.asyncio.timeout",
                   side_effect=lambda delay: timeout(0 if delay == 60 else delay)):
            task = await self.disable()
            with self.assertRaises(HomeAssistantError):
                await task
        self.assertEqual(len(self.api.writes), 2)
        self.assertEqual(self.switch.extra_state_attributes["away_request"], "unconfirmed")

    async def test_ordinary_switch_and_polls_never_issue_recovery(self):
        await self.switch.async_turn_off()
        for value in (0, 1, 0, 1):
            await self.poll(0, bso=value)
        self.assertEqual([name for name, _ in self.api.writes], ["BASE_STATION_ON_CMD"])


class SnoozeChecks(CommandChecks):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        now = self.enterContext(patch("custom_components.owlet.snooze.time"))
        now.time.return_value = self.ts
        self.api.props["ALRT_PAUSE_CMD"] = {"read_only": False}
        self.api.props["SOCK_DISCON_ALRT"]["value"] = 1
        self.sensor = OwletSnoozeSensor(self.coordinator)
        self.results = []

        @callback
        def receive(event):
            self.results.append(dict(event.data))

        self.addCleanup(self.hass.bus.async_listen("owlet_snooze_result", receive))
        await self.poll(-2, alrt=16, aps=0)

    async def service(self, context=None, **data):
        target = {"entity_id": data.pop("entity_id", self.switch.entity_id)}
        return await self.hass.services.async_call(
            "owlet", "snooze", {"confirm_snooze": True, **data}, target=target,
            blocking=True, context=context or Context(user_id="parent"),
        )

    async def send(self):
        task = await self.start()
        await self.poll(-2)
        await asyncio.sleep(0)
        self.assertFalse(self.api.writes)
        await self.poll(-1)
        self.assertEqual(await self.control(), ("ALRT_PAUSE_CMD", {"ts": self.ts}))
        return task

    def check_result(self, result):
        self.assertEqual(self.results, [{"entity_id": "switch.test_base", "result": result}])
        self.assertEqual(len(self.api.writes), 1)
        self.assertFalse(self.coordinator._listeners)
        self.assertFalse(self.switch.extra_state_attributes)

    async def test_confirm_only_on_newer_pause_then_clear_without_repeating(self):
        task = await self.send()
        await self.poll(-1, aps=1)
        await asyncio.sleep(0)
        self.assertFalse(self.results)
        self.assertFalse(task.done())
        await self.poll(0, aps=1)
        await task
        self.assertTrue(self.sensor.is_on)
        with self.assertRaises(ServiceValidationError):
            await self.service()
        await self.poll(0, aps=0)
        self.assertFalse(self.sensor.is_on)
        self.check_result("confirmed")

    async def test_unknown_status_not_off(self):
        for value in (None, True, False, -1, 2, 0.0, "0"):
            self.sock.raw_properties["REAL_TIME_VITALS"]["value"] = json.dumps(
                {**self.api.vitals, "aps": value}
            )
            self.assertFalse(self.sensor.available)
        del self.api.vitals["aps"]
        await self.poll(-1)
        self.assertFalse(self.sensor.available)
        for offset in (-31, 1):
            await self.poll(offset, aps=1)
            self.assertFalse(self.sensor.available)
        await self.poll(0, chg=2)
        self.assertFalse(self.sensor.available)
        await self.poll(0, chg=0)
        self.coordinator.last_update_success = False
        self.assertFalse(self.sensor.available)
        self.assertFalse(self.api.writes)

    async def test_target_context_permission_and_confirmation(self):
        for context in (Context(), Context(user_id="parent", parent_id="trigger")):
            with self.assertRaises(ServiceValidationError):
                await self.service(context)
        for target in ("all", ["switch.test_base", "switch.other"]):
            with self.assertRaises(ServiceValidationError):
                await self.service(entity_id=target)
        for data in ({"confirm_snooze": False}, {"confirm_snooze": "true"},
                     {"confirm_snooze": 1}, {"duration": 300}):
            with self.assertRaises(vol.Invalid):
                await self.service(**data)
        self.user.permissions.check_entity.return_value = False
        with self.assertRaises(Unauthorized):
            await self.service()
        self.assertFalse(self.api.writes)
        self.assertFalse(self.results)

    async def test_reject_invalid_stale_mixed_or_missing_alerts(self):
        for name in ("HIGH_HR_ALRT", "LOW_HR_ALRT", "HIGH_OX_ALRT", "LOW_OX_ALRT",
                     "CRIT_OX_ALRT", "SOCK_OFF", "SOCK_DISCON_ALRT", "ALRT_PAUSE_CMD"):
            for value in (None, 0 if name == "SOCK_DISCON_ALRT" else 1):
                with patch.dict(self.api.props, {name: {"value": value}}):
                    await self.poll(-1)
                    with self.assertRaises(ServiceValidationError):
                        await self.switch.async_snooze(Context(user_id="parent"))
        for changes in ({"aps": 1}, {"aps": False}, {"bso": 0}, {"chg": 1},
                        {"alrt": 17}, {"alrt": 32}, {"alrt": 0}, {"alrt": "16"}):
            with patch.dict(self.api.vitals, changes):
                await self.poll(-1)
                with self.assertRaises(ServiceValidationError):
                    await self.switch.async_snooze(Context(user_id="parent"))
        await self.poll(-31)
        with self.assertRaises(ServiceValidationError):
            await self.switch.async_snooze(Context(user_id="parent"))
        self.assertFalse(self.api.writes)
        self.assertFalse(self.results)

    async def test_status_changes_before_write(self):
        for changes in ({"aps": 1}, {"alrt": 0}, {"alrt": 24}, {"bso": 0}):
            await self.poll(-2, aps=0, alrt=16, bso=1)
            task = await self.start()
            await self.poll(-1, **changes)
            with self.assertRaises(ServiceValidationError):
                await task
        self.assertFalse(self.api.writes)
        self.assertFalse(self.results)

    async def test_duplicate_away_and_unload(self):
        task = await self.start()
        with self.assertRaises(ServiceValidationError):
            await self.service()
        with self.assertRaises(ServiceValidationError):
            await self.switch.async_start_away()
        await self.switch.async_will_remove_from_hass()
        with self.assertRaises(ServiceValidationError):
            await task
        self.assertFalse(self.api.writes)
        self.assertFalse(self.results)
        self.assertFalse(self.coordinator._listeners)

    async def test_manual_change_cancels_delayed_activation(self):
        task = await self.start()
        activating = asyncio.Event()

        async def activate(device):
            activating.set()
            await asyncio.Event().wait()

        await self.poll(-1)
        with patch.object(self.api, "activate", activate):
            async with asyncio.timeout(1):
                await activating.wait()
        await self.switch.async_turn_on()
        with self.assertRaises(HomeAssistantError):
            await task
        self.assertEqual([key for key, _ in self.api.writes], ["BASE_STATION_ON_CMD"])
        self.check_result("unconfirmed")

    async def test_other_pause_during_activation_prevents_command(self):
        task = await self.start()
        activating = asyncio.Event()

        async def activate(device):
            activating.set()
            await asyncio.Event().wait()

        await self.poll(-1)
        with patch.object(self.api, "activate", activate):
            async with asyncio.timeout(1):
                await activating.wait()
        await self.poll(0, aps=1, alrt=17)
        with self.assertRaises(HomeAssistantError):
            await task
        self.assertFalse(self.api.writes)
        self.assertEqual(self.results, [{"entity_id": "switch.test_base", "result": "unconfirmed"}])

    async def test_cloud_error_does_not_retry(self):
        self.api.error = "ALRT_PAUSE_CMD"
        task = await self.send()
        with self.assertRaisesRegex(HomeAssistantError, "Snooze unconfirmed"):
            await task
        self.check_result("unconfirmed")

    async def test_timeout_is_not_confirmation(self):
        timeout = asyncio.timeout
        with patch("custom_components.owlet.snooze.asyncio.timeout",
                   side_effect=lambda delay: timeout(0 if self.api.writes else delay)):
            task = await self.send()
            with self.assertRaisesRegex(HomeAssistantError, "Snooze unconfirmed"):
                await task
        self.check_result("unconfirmed")

    async def test_failed_poll_is_not_confirmation(self):
        task = await self.send()
        self.assertFalse(self.results)
        self.coordinator.last_update_success = False
        self.coordinator.async_update_listeners()
        with self.assertRaisesRegex(HomeAssistantError, "Snooze unconfirmed"):
            await task
        self.check_result("unconfirmed")

    async def test_disconnect_clears_without_confirmation(self):
        task = await self.send()
        await self.poll(0, alrt=0)
        with self.assertRaises(HomeAssistantError):
            await task
        self.check_result("unconfirmed")


class AutoSnoozeBase(CommandChecks):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        now = self.enterContext(patch("custom_components.owlet.snooze.time"))
        now.time.return_value = self.ts
        self.api.props["ALRT_PAUSE_CMD"] = {"read_only": False}
        self.api.props["LOW_BATT_ALRT"] = {"value": 0}
        self.api.props["LOST_POWER_ALRT"] = {"value": 0}
        self.results = []
        self.auto_events = []
        self.critical_events = []

        @callback
        def receive(event):
            self.results.append(dict(event.data))

        @callback
        def receive_auto(event):
            self.auto_events.append(dict(event.data))

        @callback
        def receive_critical(event):
            self.critical_events.append(dict(event.data))

        self.addCleanup(self.hass.bus.async_listen("owlet_snooze_result", receive))
        self.addCleanup(self.hass.bus.async_listen("owlet_auto_snooze", receive_auto))
        self.addCleanup(self.hass.bus.async_listen("owlet_critical_battery", receive_critical))
        await self.poll(-1, alrt=0, aps=0)

    async def yellow(self, offset=-1, **flags):
        self.api.props["SOCK_DISCON_ALRT"]["value"] = flags.pop("disconnect", 1)
        self.api.props["SOCK_OFF"]["value"] = flags.pop("sock_off", 0)
        alrt = flags.pop("alrt", 16)
        aps = flags.pop("aps", 0)
        extra = {
            key: flags.pop(key)
            for key in ("bat", "hr", "ox", "sc")
            if key in flags
        }
        for name, value in flags.items():
            self.api.props[name] = {"value": value}
        await self.poll(offset, alrt=alrt, aps=aps, bso=1, chg=0, **extra)

    async def auto(self):
        await self.switch.async_auto_snooze()


class AutoSnoozeChecks(AutoSnoozeBase):

    async def test_disconnect_pauses_on_the_same_poll(self):
        await self.yellow()
        await self.auto()
        self.assertEqual(await self.control(), ("ALRT_PAUSE_CMD", {"ts": self.ts}))
        self.assertEqual(len(self.api.writes), 1)
        self.assertFalse(self.results)
        self.assertEqual(self.auto_events, [{
            "entity_id": "switch.test_base", "reason": "yellow",
        }])
        self.assertEqual(self.switch.extra_state_attributes["yellow_auto_snooze_remaining"], 900)
        self.assertEqual(self.coordinator.update_interval, timedelta(seconds=2))

    async def test_sock_off_is_treated_as_yellow(self):
        await self.yellow(disconnect=0, sock_off=1, alrt=32)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])

    async def test_low_battery_alone_snoozes_until_cleared(self):
        await self.yellow(disconnect=0, alrt=4, LOW_BATT_ALRT=1)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertEqual(self.auto_events[0]["reason"], "low_battery")
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts + 900
        await self.yellow(offset=900, disconnect=0, alrt=4, LOW_BATT_ALRT=1)
        await self.auto()
        self.assertEqual(len(self.api.writes), 2)
        self.assertEqual(len(self.auto_events), 1)

    async def test_red_or_mixed_alerts_never_snooze(self):
        for name in ("HIGH_HR_ALRT", "LOW_HR_ALRT", "HIGH_OX_ALRT", "LOW_OX_ALRT",
                     "LOST_POWER_ALRT"):
            await self.yellow(**{name: 1})
            await self.auto()
            self.api.props[name]["value"] = 0
        self.assertFalse(self.api.writes)

    async def test_repeats_when_the_native_pause_ends_within_the_window(self):
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts
        await self.yellow()
        await self.auto()
        await self.yellow(aps=1)
        await self.auto()
        self.assertEqual(len(self.api.writes), 1)
        clock.time.return_value = self.ts + 60
        await self.yellow(offset=60, aps=0)
        await self.auto()
        self.assertEqual(len(self.api.writes), 2)
        self.assertEqual(len(self.auto_events), 1)

    async def test_refreshes_the_pause_before_the_native_minute_ends(self):
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts
        await self.yellow()
        await self.auto()
        clock.time.return_value = self.ts + 44
        await self.yellow(offset=44, aps=1)
        await self.auto()
        self.assertEqual(len(self.api.writes), 1)
        clock.time.return_value = self.ts + 45
        await self.yellow(offset=45, aps=1)
        await self.auto()
        self.assertEqual(len(self.api.writes), 2)
        self.assertEqual(len(self.auto_events), 1)

    async def test_retries_an_unconfirmed_pause_after_two_seconds(self):
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts
        await self.yellow()
        await self.auto()
        clock.time.return_value = self.ts + 1
        await self.yellow(offset=1)
        await self.auto()
        self.assertEqual(len(self.api.writes), 1)
        clock.time.return_value = self.ts + 2
        await self.yellow(offset=2)
        await self.auto()
        self.assertEqual(len(self.api.writes), 2)

    async def test_stops_after_fifteen_minutes_until_yellow_clears(self):
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts
        await self.yellow()
        await self.auto()
        clock.time.return_value = self.ts + 900
        await self.yellow(offset=900)
        await self.auto()
        self.assertEqual(len(self.api.writes), 1)
        self.assertEqual(self.switch.extra_state_attributes["yellow_auto_snooze_remaining"], 0)
        await self.yellow(offset=900, disconnect=0, alrt=0)
        await self.auto()
        self.assertNotIn("yellow_auto_snooze_remaining", self.switch.extra_state_attributes)
        self.assertEqual(self.coordinator.update_interval, timedelta(seconds=5))
        await self.yellow(offset=900)
        await self.auto()
        self.assertEqual(len(self.api.writes), 2)

    async def test_coordinator_update_starts_the_pause_immediately(self):
        await self.yellow()
        self.switch._handle_coordinator_update()
        async with asyncio.timeout(1):
            await self.switch._auto_task
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertFalse(self.results)

    async def test_critical_battery_turns_monitoring_off_once(self):
        await self.yellow(disconnect=0, alrt=4, LOW_BATT_ALRT=1, bat=2)
        await self.auto()
        self.assertEqual((await self.control())[0], "BASE_STATION_ON_CMD")
        self.assertEqual(self.api.writes[0][1]["val"], "false")
        self.assertEqual(self.critical_events, [{
            "entity_id": "switch.test_base", "battery": 2.0,
        }])
        self.assertFalse(self.auto_events)
        await self.poll(-1, bso=0, bat=2, alrt=4, chg=0)
        await self.auto()
        self.assertEqual(len(self.api.writes), 1)
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts + 20
        await self.poll(19, bso=1, bat=1, alrt=4, chg=0)
        self.api.props["LOW_BATT_ALRT"]["value"] = 1
        await self.auto()
        self.assertEqual(len(self.api.writes), 2)
        self.assertEqual(len(self.critical_events), 1)

    async def test_battery_above_two_percent_still_snoozes(self):
        await self.yellow(disconnect=0, alrt=4, LOW_BATT_ALRT=1, bat=3)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertFalse(self.critical_events)

    async def test_preview_medium_alarm_snoozes_without_disconnect_flag(self):
        await self.yellow(disconnect=0, alrt=0, PREVIEW_MED_PRIORITY_ALARM=1)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertEqual(self.auto_events[0]["reason"], "yellow")

    async def test_frozen_vitals_snooze_after_sixty_seconds(self):
        await self.yellow(disconnect=0, alrt=0, hr=186, ox=100)
        await self.auto()
        self.assertFalse(self.api.writes)
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts + 60
        await self.yellow(offset=59, disconnect=0, alrt=0, hr=186, ox=100)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertEqual(self.auto_events[0]["reason"], "yellow")

    async def test_red_preview_blocks_frozen_reading_snooze(self):
        await self.yellow(disconnect=0, alrt=0, hr=186, ox=100)
        await self.auto()
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts + 60
        await self.yellow(
            offset=59,
            disconnect=0,
            alrt=0,
            hr=186,
            ox=100,
            PREVIEW_HIGH_PRIORITY_ALARM=1,
        )
        await self.auto()
        self.assertFalse(self.api.writes)

    async def test_stale_or_manual_request_does_not_auto_snooze(self):
        await self.yellow()
        await self.poll(-31, alrt=16, aps=0)
        await self.auto()
        self.assertFalse(self.api.writes)
        await self.yellow()
        self.switch._request = object()
        await self.auto()
        self.assertFalse(self.api.writes)
        self.switch._request = None


class YellowCryPauseChecks(AutoSnoozeBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.pause_events = []

        @callback
        def receive_pause(event):
            self.pause_events.append(dict(event.data))

        self.addCleanup(self.hass.bus.async_listen("owlet_auto_pause", receive_pause))
        self.coordinator.cry_entity = "input_datetime.baby_last_cry"
        self.coordinator.cry_window = 300

    def set_cry_datetime(self, ts, has_date=True, has_time=True, state="2026-12-26 06:02:50"):
        self.hass.states.async_set(
            "input_datetime.baby_last_cry",
            state,
            {"has_date": has_date, "has_time": has_time, "timestamp": ts},
        )

    async def test_yellow_and_recent_datetime_cry_pauses_base_with_recovery_on(self):
        self.set_cry_datetime(self.ts - 90)
        await self.yellow()
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["BASE_STATION_ON_CMD"])
        self.assertEqual(self.api.writes[0][1]["val"], "false")
        self.assertEqual(self.pause_events, [{
            "entity_id": "switch.test_base", "reason": "yellow_cry",
        }])
        self.assertFalse(self.auto_events)
        self.assertEqual(self.switch.extra_state_attributes["auto_pause_reason"], "yellow_cry")

        await self.poll(0, bso=0, alrt=0)
        await self.auto()
        self.assertEqual(self.switch.extra_state_attributes["auto_pause_reason"], "yellow_cry")
        self.assertEqual(self.coordinator.update_interval, timedelta(seconds=5))

        await self.poll(1, bso=1, alrt=0)
        self.api.props["SOCK_DISCON_ALRT"]["value"] = 0
        await self.poll(1, bso=1, alrt=0)
        await self.auto()
        self.assertNotIn("auto_pause_reason", self.switch.extra_state_attributes)

    async def test_yellow_only_without_cry_keeps_sound_auto_snooze(self):
        await self.yellow()
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertFalse(self.pause_events)
        self.assertEqual(self.auto_events[0]["reason"], "yellow")

        self.set_cry_datetime(self.ts - 301)
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts + 2
        await self.yellow(offset=2)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD", "ALRT_PAUSE_CMD"])
        self.assertFalse(self.pause_events)

    async def test_cry_only_without_yellow_keeps_monitoring_on_and_fast_polls(self):
        self.set_cry_datetime(self.ts - 10)
        await self.poll(-1, alrt=0, aps=0, bso=1, mrs=1, chg=0)
        await self.auto()
        self.assertFalse(self.api.writes)
        self.assertFalse(self.pause_events)
        self.assertEqual(self.coordinator.update_interval, timedelta(seconds=2))

        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts + 301
        await self.poll(300, alrt=0, aps=0, bso=1, mrs=1, chg=0)
        await self.auto()
        self.assertFalse(self.api.writes)
        self.assertEqual(self.coordinator.update_interval, timedelta(seconds=5))

    async def test_recovery_mode_off_or_unknown_falls_back_to_sound_snooze(self):
        self.set_cry_datetime(self.ts - 30)
        for mrs in (0, None):
            self.api.writes.clear()
            self.api.vitals["mrs"] = mrs
            await self.yellow()
            self.switch._auto_sent_at = None
            await self.auto()
            self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
            self.assertFalse(self.pause_events)

    async def test_red_or_lost_power_alert_blocks_yellow_cry_pause(self):
        self.set_cry_datetime(self.ts - 30)
        for name in (
            "HIGH_HR_ALRT",
            "LOW_HR_ALRT",
            "HIGH_OX_ALRT",
            "LOW_OX_ALRT",
            "CRIT_OX_ALRT",
            "LOST_POWER_ALRT",
            "PREVIEW_HIGH_PRIORITY_ALARM",
        ):
            await self.yellow(**{name: 1})
            await self.auto()
            self.api.props[name]["value"] = 0
        self.assertFalse(self.api.writes)
        self.assertFalse(self.pause_events)

    async def test_low_battery_alone_snoozes_and_critical_battery_takes_priority(self):
        self.set_cry_datetime(self.ts - 30)
        await self.yellow(disconnect=0, alrt=4, LOW_BATT_ALRT=1, bat=10)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertFalse(self.pause_events)

        self.api.writes.clear()
        await self.yellow(disconnect=1, alrt=16, LOW_BATT_ALRT=1, bat=2)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["BASE_STATION_ON_CMD"])
        self.assertEqual(len(self.critical_events), 1)
        self.assertFalse(self.pause_events)

    async def test_binary_cry_sensor_ignores_initial_off_and_tracks_transitions(self):
        self.coordinator.cry_entity = "binary_sensor.baby_crying"
        self.hass.states.async_set("binary_sensor.baby_crying", "off")
        await self.switch.async_added_to_hass()
        self.addAsyncCleanup(self.switch.async_will_remove_from_hass)

        await self.yellow()
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertFalse(self.pause_events)

        self.hass.states.async_set("binary_sensor.baby_crying", "on")
        await self.hass.async_block_till_done()
        self.assertEqual(
            [name for name, _ in self.api.writes],
            ["ALRT_PAUSE_CMD", "BASE_STATION_ON_CMD"],
        )
        self.assertEqual(len(self.pause_events), 1)

    async def test_binary_cry_recent_after_turning_off(self):
        self.coordinator.cry_entity = "binary_sensor.baby_crying"
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts
        self.hass.states.async_set("binary_sensor.baby_crying", "off")
        await self.switch.async_added_to_hass()
        self.addAsyncCleanup(self.switch.async_will_remove_from_hass)

        self.hass.states.async_set("binary_sensor.baby_crying", "on")
        await self.hass.async_block_till_done()
        clock.time.return_value = self.ts + 5
        self.hass.states.async_set("binary_sensor.baby_crying", "off")
        await self.hass.async_block_till_done()
        self.assertFalse(self.api.writes)

        clock.time.return_value = self.ts + 90
        await self.yellow(offset=89)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["BASE_STATION_ON_CMD"])
        self.assertEqual(len(self.pause_events), 1)

    async def test_retries_unconfirmed_off_and_does_not_fight_manual_resume(self):
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts
        self.set_cry_datetime(self.ts - 30)
        await self.yellow()
        await self.auto()
        self.assertEqual(len(self.api.writes), 1)

        clock.time.return_value = self.ts + 1
        await self.yellow(offset=1)
        await self.auto()
        self.assertEqual(len(self.api.writes), 1)

        clock.time.return_value = self.ts + 2
        await self.yellow(offset=2)
        await self.auto()
        self.assertEqual(len(self.api.writes), 2)
        self.assertEqual(len(self.pause_events), 1)

        clock.time.return_value = self.ts + 4
        await self.poll(4, bso=0, alrt=0)
        await self.auto()

        await self.switch.async_turn_on()
        self.assertNotIn("auto_pause_reason", self.switch.extra_state_attributes)
        clock.time.return_value = self.ts + 6
        await self.yellow(offset=6)
        await self.auto()
        self.assertEqual(
            [name for name, _ in self.api.writes],
            ["BASE_STATION_ON_CMD", "BASE_STATION_ON_CMD", "BASE_STATION_ON_CMD", "ALRT_PAUSE_CMD"],
        )

        clock.time.return_value = self.ts + 10
        self.set_cry_datetime(self.ts + 10)
        await self.yellow(offset=10)
        await self.auto()
        self.assertEqual(self.api.writes[-1][0], "BASE_STATION_ON_CMD")
        self.assertEqual(self.api.writes[-1][1]["val"], "false")
        self.assertEqual(len(self.pause_events), 2)

    async def test_iso_sensor_and_invalid_cry_values(self):
        self.set_cry_datetime(self.ts - 10, has_date=False, has_time=True)
        await self.yellow()
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertFalse(self.pause_events)

        self.api.writes.clear()
        self.switch._auto_sent_at = None
        self.coordinator.cry_entity = "sensor.baby_last_cry"
        self.hass.states.async_set("sensor.baby_last_cry", "2026-12-26T06:00:00")
        await self.yellow()
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["ALRT_PAUSE_CMD"])
        self.assertFalse(self.pause_events)

        self.api.writes.clear()
        self.hass.states.async_set("sensor.baby_last_cry", stamp(self.ts - 45))
        await self.yellow()
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["BASE_STATION_ON_CMD"])
        self.assertEqual(len(self.pause_events), 1)

    async def test_frozen_vitals_with_cry_pauses_base(self):
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts
        self.set_cry_datetime(self.ts)
        await self.yellow(disconnect=0, alrt=0, hr=165, ox=98)
        await self.auto()
        self.assertFalse(self.api.writes)

        clock.time.return_value = self.ts + 60
        await self.yellow(offset=59, disconnect=0, alrt=0, hr=165, ox=98)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["BASE_STATION_ON_CMD"])
        self.assertEqual(len(self.pause_events), 1)

    async def test_holds_auto_pause_event_until_ha_started(self):
        self.hass.set_state(CoreState.not_running)
        await self.switch.async_added_to_hass()
        self.addAsyncCleanup(self.switch.async_will_remove_from_hass)
        self.set_cry_datetime(self.ts - 15)
        await self.yellow()
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["BASE_STATION_ON_CMD"])
        self.assertFalse(self.pause_events)
        self.hass.set_state(CoreState.running)
        self.hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await self.hass.async_block_till_done()
        self.assertEqual(self.pause_events, [{
            "entity_id": "switch.test_base", "reason": "yellow_cry",
        }])

    async def test_resume_after_pause_resets_frozen_vitals_timer(self):
        clock = patch("custom_components.owlet.snooze.time").start()
        self.addCleanup(patch.stopall)
        clock.time.return_value = self.ts
        self.set_cry_datetime(self.ts)
        await self.yellow(disconnect=0, alrt=0, hr=165, ox=98)
        await self.auto()
        self.assertFalse(self.api.writes)

        clock.time.return_value = self.ts + 30
        await self.poll(30, bso=0, alrt=0, hr=165, ox=98)
        await self.auto()

        clock.time.return_value = self.ts + 120
        self.set_cry_datetime(self.ts + 110)
        await self.poll(119, bso=1, alrt=0, hr=165, ox=98)
        await self.auto()
        self.assertFalse(self.api.writes)
        self.assertFalse(self.pause_events)

        clock.time.return_value = self.ts + 180
        await self.poll(179, bso=1, alrt=0, hr=165, ox=98)
        await self.auto()
        self.assertEqual([name for name, _ in self.api.writes], ["BASE_STATION_ON_CMD"])
        self.assertEqual(len(self.pause_events), 1)

    async def test_yellow_cry_pause_write_times_out_cleanly(self):
        self.set_cry_datetime(self.ts - 15)
        await self.yellow()

        async def stalled(_state):
            await asyncio.Event().wait()

        timeout = asyncio.timeout
        with (
            patch.object(self.sock, "control_base_station", side_effect=stalled),
            patch(
                "custom_components.owlet.switch.asyncio.timeout",
                side_effect=lambda delay: timeout(0 if delay == 15 else delay),
            ),
        ):
            await self.auto()
        self.assertEqual(len(self.pause_events), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
