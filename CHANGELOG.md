# Changelog

<!--next-version-placeholder-->
## 2026.12.9 (2026-12-27)

- Reset frozen-reading tracking while monitoring is off or charging so resuming
  monitoring after a pause does not immediately trigger a false frozen-reading
  yellow alert on the first poll.
- Bound automatic `BASE_STATION_ON_CMD` off writes (yellow-cry pause and
  critical-battery stop) to a 15-second timeout so a stalled cloud write cannot
  block subsequent checks.

## 2026.12.8 (2026-12-26)

- Add optional cry-assisted yellow pause in integration options (`cry_entity`
  and `cry_window`, default 300 seconds). When a compatible V3 base has a
  yellow alert while crying is active or inside the recent window and Recovery
  Mode is confirmed on, monitoring is turned off (`BASE_STATION_ON_CMD` off)
  with Recovery Mode left on so the base stops flashing and resumes once the
  baby settles. **All health alerts stop while monitoring is off.**
- Emit `owlet_auto_pause` (`reason: yellow_cry`) once per episode, set switch
  attribute `auto_pause_reason: yellow_cry` while paused, and poll every 2
  seconds during a recent cry while monitoring and Recovery Mode are on.
- Keep existing sound-only auto-snooze for yellow alerts without crying, for
  low-battery alerts above 2%, or when Recovery Mode is off or unknown. Never
  auto-pause on red health alerts, lost power, charging, or stale data, and do
  not re-pause on the same cry after a manual resume.
- Drop fast polling back to `scan_interval` once monitoring turns off.

## 2026.12.7 (2026-12-22)

- Keep yellow auto-snooze going for up to 15 minutes.
- Poll every 2 seconds while a yellow or battery alert may need a pause, retry
  an unconfirmed pause after 2 seconds, and refresh Dream's 60-second pause
  after 45 seconds so the station does not start sounding between pauses.

## 2026.12.6 (2026-12-21)

- Detect yellow alarms from more than the sock-disconnect and sock-off flags:
  medium-priority preview, low-integrity readings, lost sock connection,
  invalid vitals, the disconnect alert bit, and heart rate plus oxygen that
  stay frozen for 60 seconds. A yellow alarm can sound while those two flags
  stay off.
- Do not block auto-snooze just because a health-alert property is missing or
  null. An explicit red alert still blocks it.

## 2026.12.5 (2026-12-20)

- Turn monitoring off when the sock battery is 2% or lower, and emit one
  `owlet_critical_battery` event. **All health alerts stop while monitoring
  is off.** If Recovery Mode restarts monitoring while the battery is still
  critical, it is turned off again without a second event.

## 2026.12.4 (2026-12-20)

- Hold the `owlet_auto_snooze` event until Home Assistant has finished
  starting, so the first push is not lost during a restart.

## 2026.12.3 (2026-12-20)

- Auto-snooze low-battery alerts as well as yellow sock alerts. Battery
  pauses continue until charging or the alert clears. Yellow still stops
  after five minutes unless a battery alert is also active.
- Emit one `owlet_auto_snooze` event at the start of each auto-snooze
  episode.

## 2026.12.2 (2026-12-20)

- Automatically snooze yellow Dream Sock alerts (sock disconnect or sock off)
  for up to five minutes. The pause is requested on the same poll that first
  sees the yellow alert, then repeated when the native 60-second pause ends.
- Never auto-snooze red health alerts, low battery, lost power, or mixed
  higher-priority alarms. Manual `owlet.snooze` stays a confirmed one-shot.
- Eight new offline checks; no live alarm-delivery test.

## 2026.12.1 (2026-12-20)

- Add a read-only **Alert snoozed** sensor on compatible V3 bases.
- Add `owlet.snooze` for one manually confirmed 60-second sound pause during
  a sock disconnect. Check the child and sock first. This is not a selective
  mute. It leaves monitoring and Recovery Mode unchanged.
- Report confirmed and unconfirmed attempts through `owlet_snooze_result`.
  Twelve new offline checks; no live command or alarm delivery test.

## 2026.12.0 (2026-12-19)

- Add read-only Recovery Mode status for compatible V3 Dream Sock bases.
- Add the user-confirmed `owlet.start_away` action. It requests a pause and
  disables automatic recovery for the session only after observing the pause.
  **All health alerts stop while paused. Resume manually.**
- Add 16 offline Away checks. Live command acceptance is not verified.
- Based on [jensdufour/owlet](https://github.com/jensdufour/owlet) v2026.10.2
  plus its English reauthentication correction.

## 2026.10.2 (2026-10-26)

- Bundle the original Owlet icon for HACS branding validation after its removal
	from the central Home Assistant brands repository.
- Correct the fork documentation to identify the existing Apache-2.0 license.
- No sensor, polling, dependency, account migration or device-control changes.

## 2026.10.1 (2026-10-03)

- Preserve the existing manual base-station switch when V3 samples are stale;
	keep the original charging restriction. Extend the native regression to cover
	this case. No device command is issued by the test or the update.

## 2026.10.0 (2026-10-03)

First experimental, AI-assisted maintenance release of the archived upstream.

- Fix current HA options/coordinator APIs, apply polling changes, and avoid
	reloading on ordinary token refresh.
- Fix expired-token errors, validate device discovery at login, persist latest
	tokens, classify temporary failures and bound cloud calls to 30 seconds.
- Include the region in account identity with a v1-to-v2 migration.
- Hide missing/stale V3 vital readings, expose the source timestamp and handle
	unknown sleep states without reporting a false awake state.
- Keep the reverted `pyowletapi==2025.4.1` pin, correct translations, and add
	eleven runnable native-HA regressions. Add fork, AI and safety disclosures.

EU sign-in/discovery passed for a charging V3 sock. Active/overnight monitoring,
world-region accounts, camera support and alarm reliability are not validated.

## 2025.4.3 (2025-04-15)
### Fix
* Changes to how the sensors are stored to solve the issue where only one device is added, thanks [`@MarjovanLier`](https://github.com/MarjovanLier). ([`1244bff`](https://github.com/ryanbdclark/owlet/commit/1244bffcb48d7337a9d7a0da518959fe4b31a230))

## 2025.4.2 (2025-04-14)
### Fix
* Bumping pyowletapi to 2025.4.1, should hopefully stop issue where only one device was added to HA. ([`d323cbf`](https://github.com/ryanbdclark/owlet/commit/d323cbfd11411ff34866ead492de10c109c72689))

## 2025.4.1 (2025-04-11)
### Fix
* Changes to stop errors after refactoring pyowletapi ([`6b343a7`](https://github.com/ryanbdclark/owlet/commit/6b343a76caad3375e10c80f4d26942a1bbbb831d))

## 2025.4.0 (2025-04-11)
### Fix
* Bumping pyowletapi to 2025.4.0 ([`268365c`](https://github.com/ryanbdclark/owlet/commit/268365ccd428418dd5707f0569ce738b54a12fdd))

## 2024.10.1 (2024-10-09)
### Feature
* Base station has now been removed from binary sensors and added as a switch ([`f63e0a6`](https://github.com/ryanbdclark/owlet/commit/f63e0a6dfeab1a05ba09ef3e0087cb404ba0dac4))
### Fix
* Bump pyowletapi to 2024.10.1 ([`82823be`](https://github.com/ryanbdclark/owlet/commit/82823be1c8265d2b9431771136853febef648650))
* Fix strings for password and connection error in all languages ([`14787e0`](https://github.com/ryanbdclark/owlet/commit/14787e03c4d275f46f446921a3ee133fc7cfd1b1))
* Add state class to battery minutes and O2 saturation 10 minute average ([`0991eb3`](https://github.com/ryanbdclark/owlet/commit/0991eb31d919f3ee9f65ece793166d7ee3e33c38))

## 2024.9.1 (2024-09-26)
### Feature
* Now includes French translation, thanks [`@Julien80`](https://github.com/Julien80) ([`f3c853e`](https://github.com/ryanbdclark/owlet/commit/f3c853e2d7243d766889f2d18c718819da30e4be))

## 2024.6.1 (2024-06-17)
### Fix
* Bumping pyowletapi to 2024.6.1 to resolve setup errors ([`52710ba`](https://github.com/ryanbdclark/owlet/commit/52710ba7de53fd07195537c2a5fd2f95bc7dfd1a))

## 2024.5.1 (2024-05-13)
### Feature
* As per HA core patterns, certain sensors will now show as unavailable when sock is charging ([`ceade24`](https://github.com/ryanbdclark/owlet/commit/ceade24851479b8c9bc60b7b8bed74a7bdb927e9))
* Oxygen 10 minute average now only shows a figure if it is between 0 and 100 this avoids skewing by 255 values before the 10 minutes is reached, thanks @coreywillwhat ([`5e17ecd`](https://github.com/ryanbdclark/owlet/commit/5e17ecdeb2aca5bbb35f19ca5795a2c5e0f776ab))
### Fix
* Refactoring as per core maintainers suggestions ([`ceade24`](https://github.com/ryanbdclark/owlet/commit/ceade24851479b8c9bc60b7b8bed74a7bdb927e9))


## 2024.3.1
### Feature
* Base station on added as binary sensor ([`50c55dc`](https://github.com/ryanbdclark/owlet/commit/50c55dcfd30d15027155a8f1d05340238501522d))

### Fix
* Bumping pyowletapi to 2024.3.2 ([`50c55dc`](https://github.com/ryanbdclark/owlet/commit/50c55dcfd30d15027155a8f1d05340238501522d))
* UI config now allows you to set interval to 5 seconds, previously the minimum was 10 ([`50c55dc`](https://github.com/ryanbdclark/owlet/commit/50c55dcfd30d15027155a8f1d05340238501522d))

## 2023.11.2 (2023-11-23)
### Feature
* Support added for V2 sock ([`50fe1a8`](https://github.com/ryanbdclark/owlet/commit/50fe1a87656b7d6413d06f06f3650fd0bfb48e02))
* Added tests for binary sensors ([`50fe1a8`](https://github.com/ryanbdclark/owlet/commit/50fe1a87656b7d6413d06f06f3650fd0bfb48e02))
### Fix
* Bumping pyowletapi to 2023.11.4 to allow V2 support ([`50fe1a8`](https://github.com/ryanbdclark/owlet/commit/50fe1a87656b7d6413d06f06f3650fd0bfb48e02))
* Refactoring ([`50fe1a8`](https://github.com/ryanbdclark/owlet/commit/50fe1a87656b7d6413d06f06f3650fd0bfb48e02))
* Corrected spelling of sock disconnected sensor ([`50fe1a8`](https://github.com/ryanbdclark/owlet/commit/50fe1a87656b7d6413d06f06f3650fd0bfb48e02))

## 2023.11.1 (2023-11-16)
### Fix
* Bumping pyowletapi to 2023.11.1 ([`3acf847`](https://github.com/ryanbdclark/owlet/commit/3acf8473526665382b44ef6325d708a6c62fff45))
* Sensors and binary sensors are now only created where the sock contains that property, this stops errors where different sock versions have different properties ([`3acf847`](https://github.com/ryanbdclark/owlet/commit/3acf8473526665382b44ef6325d708a6c62fff45))

## 2023.9.1 (2023-09-20)
### Fix
* Bumping pyowletapi to 2023.9.1 to allow for revisions ([`0a7f703`](https://github.com/ryanbdclark/owlet/commit/0a7f70310080a129c988e9607331baa2f6c691e0))
* New revision of sock, revision 5 doesn't report all vitals as before, this would cause the integration to fail to update. Have adjusted the integration to detect the revision and ignore the vitals that are no longer reported ([`0a7f703`](https://github.com/ryanbdclark/owlet/commit/0a7f70310080a129c988e9607331baa2f6c691e0))


## 2023.8.1 (2023-08-21)
### Feature
* 2 new sensors, movement and movement bucket disabled by default, thanks [`@seanford`](https://github.com/seanford) ([`575b213`](https://github.com/ryanbdclark/owlet/commit/575b213ddd732779cd7938e575fc87c8881a69b0))

### Fix
* Various refactoring tasks completed to make this integration more inline with home assistants style guidelines ([`2cd46c1`](https://github.com/ryanbdclark/owlet/commit/c45959b123a6e5f77747475f11d3d3ab67859756))
* Added new sensors to strings jsons ([`2cd46c1`](https://github.com/ryanbdclark/owlet/commit/c45959b123a6e5f77747475f11d3d3ab67859756))

## 2023.7.2 (2023-07-04)
### Fix
* Bumping pyowletapi version to 2023.7.2 ([`c45959b`](https://github.com/ryanbdclark/owlet/commit/c45959b123a6e5f77747475f11d3d3ab67859756))

## 2023.7.1 (2023-07-03)
### Fix
*  Bumping pyowletapi to 2023.7.1 ([`c693fef`](https://github.com/ryanbdclark/owlet/commit/c693fefbf3dba8f35802b87d064401dadbb211b5))
  
## 2023.5.7 (2023-05-30)
### Fix
* Fixed issue with binary sensors not loading, caused by change to way the coordinators are stored ([`8d17317`](https://github.com/ryanbdclark/owlet/commit/8d173174e286b0451cbb2c0d4ae3087028d1ea23))

## 2023.5.6 (2023-05-30)
### Fix
* In light of submitting this as a pull request to the core of HA there have been some refactoring changes to comply with HA's style requirements
* Sensor names now moved to strings file to allow for translations
* Coordinator now properly handles multiple devices
* Spelling of signal strength sensor corrected

### Feature
* Tests added

## 2023.5.5 (2023-05-19)
#### Fix
* Owlet refresh token becomes invalid after 24 hours. Meant that after 1 day the integration would stop working. Moved to pyowletapi v2023.5.28 which uses different refresh token, should no longer need reconfiguring after 24 hours ([`dc58b19`](https://github.com/ryanbdclark/owlet/commit/0141f7d01a9ac9b3e1dcc74cabb896e19bd4a821))

## 2023.5.4 (2023-05-17)
#### Fix
* Bumping to pyowletapi 2023.5.25

## 2023.5.3 (2023-05-17)
#### Fix
* Bumping to pyowletapi 2023.5.24
* Reauthing now no longer re adds users' password to config entry

## 2023.5.2 (2023-05-16)
#### Feature
* Integration now makes use of refresh token from pyowletapi to reauthenticate, user password in no longer stored by integration ([`dc710a1`](https://github.com/ryanbdclark/owlet/commit/dc710a1783a4cad9d6cf355240fe12ac779a87ef))
* New sensors create for baby sleep state ([`9b3392b`](https://github.com/ryanbdclark/owlet/commit/9b3392bdbcd82015ed31d3a50a517e4e22905684))
 
## 2023.5.1 (2023-05-15)
#### Feature
* Changed versioning to date based
### Fix
* Bumping to pyowletapi 2023.5.21 to fix issue with unawaited authentication call, should resolve issue with refreshing authentication ([`228d54b`](https://github.com/ryanbdclark/owlet/commit/228d54b6414e0b9171064254246d1f36c3af8f5b))


## v1.5.0 (2023-05-12)
### Feature
* Now supports reauthentication if credentials have expired/no longer work
* Better error handling when configuring integration, will notify user of incorrect credentials

### Fix
* Removed Owlet specific constants, now using homeassistant generic constants
* On initialisation the integration would crash when trying to update the auth token, the integration would then have to be deleted and setup again
