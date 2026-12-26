# Owlet Custom Integration

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]

[![License][license-shield]][license]

[![hacs][hacsbadge]][hacs]
[![Project Maintenance][maintenance-shield]][user_profile]

Home Assistant integration for Owlet Smart Sock and Dream Sock. This fork adds
read-only **Recovery Mode** and **Alert snoozed** sensors, confirmed **Start Away**
and **Snooze disconnect sound** actions, V3 auto-snooze for yellow and
low-battery alerts, and a critical-battery monitoring stop.
[Install with HACS](#installation).

## Fork and AI disclaimer

This **unofficial, experimental fork** builds on
[jensdufour/owlet](https://github.com/jensdufour/owlet), which maintains the
archived [ryanbdclark/owlet](https://github.com/ryanbdclark/owlet) integration.
We are working on this fork **with the aid of AI**. AI-assisted changes
are reviewed and tested, but that does not guarantee correctness or reliability.
Original authors retain their attribution and the existing Apache-2.0 license.

This project is not affiliated with or endorsed by Owlet. It depends on an
unofficial cloud API and can fail, lag, or stop working without notice. **Do not
use it for medical decisions, as a safety system, or as your sole alarm.** Keep
using the official Owlet hardware/app and the manufacturer's instructions.
Installing this integration does not validate medical accuracy or alarm delivery.

## Snooze disconnect sound

Check the child and sock first. For a current sock disconnect, use **Owlet:
Snooze disconnect sound** in Home Assistant, select one base switch and confirm.
The `owlet.snooze` action requires a direct user call with `confirm_snooze: true`.
It requests [Dream’s native 60-second sound pause](https://support.owletcare.com/hc/en-us/articles/22580258461197)
once. **This is not a selective mute.** It can silence sounds on the base and in
Dream. Check the base light and app. New notifications can sound. It does not
change monitoring, Recovery Mode or phone preferences. Polling continues, but
a disconnected sock may not provide readings.

The action checks for a newer V3 cloud sample with only a disconnect
(`alrt == 0x10`), a matching disconnect flag, no sock-off or reported health
alerts, monitoring on and no current pause. Invalid data or no fresh sample
within 15 seconds blocks the request. There is no duration option or automatic
retry. The command has only been tested offline.

**Alert snoozed** reads `REAL_TIME_VITALS.aps`, not a countdown. It is unavailable
on missing, invalid, charging or stale samples (over 30 seconds at poll time).
After a write attempt, listen for the HA event `owlet_snooze_result` with
`entity_id` (the base switch) and `result`: `confirmed` means a newer sample
reported a pause; `unconfirmed` means check the base and Dream immediately.
A cloud response alone is not confirmation. No event is emitted for a rejected
preflight or a pause made outside HA.

## Yellow and battery auto-snooze

On compatible V3 bases, yellow alerts are snoozed automatically for up to 15
minutes. Yellow includes sock disconnect, sock off, a medium-priority preview
alarm, a low-integrity reading, a lost sock connection, invalid vitals, and
heart rate plus oxygen that stay frozen for 60 seconds. Low-battery alerts above 2% are snoozed
until charging starts or the alert clears. At 2% battery or lower, monitoring
is turned off. **All health alerts stop while monitoring is off.** If Recovery
Mode turns monitoring back on while the battery is still critical, it is
turned off again. The integration requests Dream’s native
60-second pause on the same poll that first reports a snoozable alert, retries
quickly if the base has not paused yet, and refreshes the pause before that
minute ends. While a pause may be needed it polls every 2 seconds. The base
light still shows a snoozed alert.

The first pause of an episode emits `owlet_auto_snooze` with `entity_id` and
`reason` (`yellow`, `low_battery`, or `yellow_low_battery`). A critical-battery
stop emits `owlet_critical_battery` once with `entity_id` and `battery`. Later
repeats do not emit another event. While a yellow auto-snooze window is open,
the base switch reports `yellow_auto_snooze_remaining` in seconds.

If you configure an optional **Baby crying entity** (`binary_sensor`,
`input_boolean`, `input_datetime`, `sensor`, or `event`) and **Recent crying
window** (default 300 seconds) in the integration options, a V3 yellow alert
that occurs while crying is active or inside that window pauses the base
station (`BASE_STATION_ON_CMD` off) **with Recovery Mode left on**, stopping
both the sound and the flashing yellow light until Recovery Mode resumes
monitoring once the baby settles (or you resume manually). **All health alerts
stop while monitoring is off.** If Recovery Mode is off or unknown, if no cry
was detected inside the window, or for low-battery-only alerts above 2%, the
integration keeps sound-only auto-snooze instead of pausing monitoring. Red
heart-rate or oxygen alerts, lost power, charging, and stale data never
auto-pause or auto-snooze. Each auto-pause episode emits `owlet_auto_pause`
once with `entity_id` and `reason: yellow_cry` and sets switch attribute
`auto_pause_reason: yellow_cry` until monitoring resumes or changes manually.
A consumed cry will not re-pause monitoring after a manual resume.

Auto-snooze does not run for red heart-rate or oxygen alerts, lost power,
charging, or stale data. It does not change monitoring or Recovery Mode, and
it does not emit `owlet_snooze_result`. The base station sounds locally as
soon as the alert condition is met. Home Assistant only sees that through
cloud polling, so the first beep can start before the pause arrives. Snooze
also requires an active alert, so it cannot be sent during the silent
pre-alert window. This is not a medical or safety system.

## Supervised Away

**Away stops all Owlet health alerts, not just disconnect alerts.** It is not a timed snooze.
Use only during direct care. Resume manually and verify fresh readings in
Dream. The collector keeps polling, but readings are not guaranteed.

The read-only **Recovery mode** sensor reports the current Dream V3
`REAL_TIME_VITALS.mrs` value. Missing, stale or invalid data is unavailable.
The sensor has been observed on a live base. **The command has only been tested
offline.** Firmware and cloud support may vary.

While the sock is still connected, use a dashboard button with an explicit
confirmation, never a state trigger. Replace `switch.example_base_station_on`
with your Owlet base switch:

```yaml
type: button
name: Start Away
tap_action:
  action: perform-action
  perform_action: owlet.start_away
  target:
    entity_id: switch.example_base_station_on
  data:
    confirm_stop_alerts: true
  confirmation:
    text: Stop all health alerts and disable Recovery Mode for this session? Resume manually.
hold_action:
  action: none
```

The action checks one connected base, waits for a new poll, requests a pause
and waits for a newer sample showing the base off. If recovery is still on,
it sends one `mon_recovery` request and checks both the matching cloud
acknowledgment and newer telemetry. The switch attribute `away_request`
reports pending, confirmed or unconfirmed. On error, check the base and
Dream → Sock Control Hub. Regular switch operations do not start Away.
No startup, reconnect, alarm or retry handler sends a command. Configure an
independent return reminder; this integration does not schedule a restart.

## Installation

Requires Home Assistant **2026.9.4 or newer**. The integration keeps the `owlet`
domain: do not install the upstream and this fork side by side.

1. Back up Home Assistant. In HACS, add `https://github.com/happyx94/owlet`
	under **Custom repositories**, category **Integration**.
2. Download **Owlet** from `happyx94/owlet`, then restart Home Assistant Core.
3. Open **Settings > Devices & services > Add integration > Owlet Smart Sock**.
	Select `europe` for an EU account, otherwise `world`, and enter your Owlet login.

When switching from upstream, preserve the existing Owlet config entry and device
registry. Replace only the HACS source/package. Existing account identities migrate
to include the region; device/entity unique IDs remain unchanged. If HACS refuses
two repositories for the same domain, remove the old HACS download first, install
the fork before restarting, and do not delete the configured integration.

For manual installation, extract [owlet.zip](https://github.com/happyx94/owlet/releases/latest/download/owlet.zip)
into `custom_components/owlet/` and restart Core. Back up the old component
first. To roll back, restore that directory and restart Core. **Installing an
upstream release replaces the Away feature.**

The password is used for sign-in, not saved by this integration. HA stores the
account and refresh tokens in its own config-entry storage; protect HA backups.
Never post passwords, tokens, device serials, raw cloud responses or unredacted
diagnostics in an issue.

## Usage

The integration polls the Owlet cloud and exposes sock readings, alerts, and
the base-station switch.

Binary sensors, when the device reports them:

- Charging, awake, sock off
- High/low heart rate, high/low/critical oxygen, low/critical battery, lost
  power, sock disconnected
- On V3 bases: Recovery Mode and Alert snoozed

Sensors, when the device reports them:

- Battery percentage, battery remaining, oxygen saturation, oxygen 10-minute
  average, heart rate, signal strength, skin temperature
- Sleep state, movement, movement bucket
- Diagnostic **Last cloud update** timestamp on V3 socks

The **Base station on** switch keeps its charging restriction. Stale vitals do
not block an explicit manual switch action. **Start Away** and **Snooze
disconnect sound** require fresh data and a direct confirmed call.

## Options

- Seconds between polling. Default is 5 seconds; minimum is 5 seconds.
- Optional **Baby crying entity** (`binary_sensor`, `input_boolean`,
  `input_datetime`, `sensor`, or `event`) and **Recent crying window**
  (0–1800 seconds, default 300) for cry-assisted yellow pause with Recovery
  Mode on. Leave the entity blank to keep sound-only yellow auto-snooze.
- Saving a changed option reloads only the Owlet entry. Ordinary token
  refreshes do not reload it. Cloud operations time out after 30 seconds;
  temporary connection/discovery failures use HA's native retry path.

## Freshness and limitations

V3 vital/sleep entities become unavailable while charging, when required fields
are missing, or when the cloud's `REAL_TIME_VITALS.data_updated_at` is absent,
invalid, in the future, or older than **120 seconds**. Last cloud update is the
source timestamp, not a claim that each successful poll obtained a new sample.
Diagnostic/alert values can still be old; check the source timestamp. V2 lacks a
shared vitals timestamp and does not get this freshness check.

This detects stale V3 vitals; it does **not** repair an upstream cloud/base-station
freeze. Old samples while charging or monitoring is off are normal. Sensor
support varies by model, firmware, region and app. Camera support, next sleep
windows and the upstream transient charging/battery spike
remain outside this release. Long-running active monitoring, real token expiry,
world-region accounts and physical alarm delivery have not been live-validated.

## Development and verification

Agent and maintainer notes are in [AGENTS.md](AGENTS.md). The 12 runtime, 16 Away,
12 snooze, 15 auto-snooze/critical-battery and 12 cry-pause checks use native Home Assistant
classes. The command tests use an offline transport, not a live account or
station. Run both suites under Home Assistant 2026.9.4:

```sh
python -m pip install homeassistant==2026.9.4 pyowletapi==2025.4.1
python tests/check_runtime.py
python tests/check_away.py
```

Run in an isolated Linux environment with Python 3.14, not in your production HA
environment. CI runs the same native checks inside the Home Assistant 2026.9.4
image, plus hassfest and HACS validation. The older `test_*.py` files are
inherited HA Core fixtures, not a standalone test suite.

HACS branding is bundled at `custom_components/owlet/brand/icon.png`. The icon is
the original Owlet asset from [Home Assistant brands](https://github.com/home-assistant/brands/blob/03dcc9c3436e48c295fe9ca3055ee5ddfda47cb3/custom_integrations/owlet/icon.png),
not a replacement logo. Keep it in the integration and release archive; HACS can
no longer rely on the centrally hosted Owlet brand.

For a release, validate the changes, commit and tag them, then attach `owlet.zip`
created with `git archive --format=zip -o owlet.zip <tag>:custom_components/owlet` to that
GitHub release. HACS installs the published archive. Report reproducible failures
in [this fork's issues](https://github.com/happyx94/owlet/issues).

---

[commits-shield]: https://img.shields.io/github/commit-activity/w/happyx94/owlet?style=for-the-badge
[commits]: https://github.com/happyx94/owlet/commits/main
[hacs]: https://github.com/hacs/integration
[hacsbadge]: https://img.shields.io/badge/HACS-Custom-orange.svg?style=for-the-badge
[license]: LICENSE
[license-shield]: https://img.shields.io/github/license/happyx94/owlet.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/status-experimental%20AI--assisted%20fork-orange.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/happyx94/owlet.svg?style=for-the-badge
[releases]: https://github.com/happyx94/owlet/releases
[user_profile]: https://github.com/happyx94
[add-integration]: https://my.home-assistant.io/redirect/config_flow_start?domain=owlet
[add-integration-badge]: https://my.home-assistant.io/badges/config_flow_start.svg
