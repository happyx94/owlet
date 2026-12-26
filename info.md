# Owlet Custom Integration

Unofficial, experimental fork of the archived
[ryanbdclark/owlet](https://github.com/ryanbdclark/owlet), maintained with the aid
of AI. Not affiliated with Owlet. Not a medical or safety system, and not a
replacement for the official hardware/app or alarms.

This fork adds Recovery Mode status and a confirmed **Start Away** action for
compatible Dream Sock bases. **Away stops all health alerts.** Resume manually
and verify readings in Dream. The command has only been tested offline.

**Snooze disconnect sound** requests one 60-second sound pause after a
manual confirmation. Check the child and sock first. Sounds are not filtered by
alert type. **Alert snoozed** reports the base’s status. This command has only
been tested offline and does not change monitoring or Recovery Mode.

Compatible V3 bases also auto-snooze yellow sock disconnect and sock-off
alerts for up to 15 minutes, and low-battery alerts above 2% until charging.
Optionally, configure a Home Assistant baby-crying entity in Owlet options to
pause monitoring with Recovery Mode left on during a yellow alert while crying
is active or recent, stopping both the sound and flashing base light.
At 2% battery or lower, monitoring is turned off. **All health alerts stop while
monitoring is off.** Red health alerts are never auto-snoozed or auto-paused.

## Installation

1. Back up HA. Add `happyx94/owlet` as a HACS custom **Integration** repository.
2. Download the fork and restart Home Assistant Core (2026.9.4 or newer).
3. Add **Owlet Smart Sock** in Devices & services; choose `europe` for EU accounts.

Do not install both forks together or delete an existing Owlet config entry just
to change the HACS source. See the [README](https://github.com/happyx94/owlet)
for migration, freshness limits, validation scope and safe issue reporting.
