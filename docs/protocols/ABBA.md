# ABBA Protocol (HeaterCC)

**Integration mode:** 5
**Controller app and hardware evidence:** AirHeaterCC command behavior and
confirmed HeaterCC hardware captures

## Transport

| Item | Value |
| --- | --- |
| Service | `0000FFF0-0000-1000-8000-00805F9B34FB` |
| Legacy notify | `0000FFF1-0000-1000-8000-00805F9B34FB` |
| Hybrid notify (inside FFF0) | `0000FFE0-0000-1000-8000-00805F9B34FB` |
| Hybrid write (inside FFF0) | `0000FFE1-0000-1000-8000-00805F9B34FB` |
| Legacy write | `0000FFF2-0000-1000-8000-00805F9B34FB` |
| Notification header | `AB BA` |
| Command header | `BA AB` |

The coordinator verifies characteristic direction. A split FFF0 layout with
FFF1 write and FFF2 notify is DZ06 Neo, not legacy ABBA.

AirHeaterPro and AirHeaterCC 1.2.0 also accept service FFE0 and writer FFE1
with an independent notification endpoint. The integration tries this path
when FFE1 is write-only and exactly one characteristic in that service can
notify. It requires an ABBA status reply to a read-only query before sending
the clock packet. Combined FFE1 remains on the existing AA-family path.

For ABBA commands on legacy FFF2 or hybrid FFE1, a characteristic advertising only `write`
uses an acknowledged GATT write. Characteristics supporting
`write-without-response` retain that write type. The same rule applies to the
ABBA identification probe before protocol selection. A GATT acknowledgement
is not a heater status response; a parsed notification is still required.

AirHeaterCC's `utils/ecBLEApp.js` writes through the discovered FFF2
characteristic without forcing `writeNoResponse`. Its bundled Android
`BluetoothBaseAdapter.writeBLECharacteristicValue()` likewise preserves the
characteristic's native write type.

## Connection initialization

After subscribing to legacy FFF1 notifications, AirHeaterCC and AirHeaterPro
send the `BA AB 05 EA` clock packet without waiting for an initial status
report, then request `BA AB 04 CC` status after 500 ms. The integration follows
that ordering; only a validated `AB BA 11 CC` reply confirms initialization.
AirHeaterPro also repeats initialization without requiring telemetry. If the
first attempt is unanswered, the integration retries on a subsequent poll of
the existing connection rather than waiting for status before retrying. Once
validated, normal polls retain the initialized connection. Reconnect starts a
fresh initialization. Cancelled connection setup disconnects the partial session,
so the next attempt reconnects and subscribes again.

For an ambiguous legacy Hcalory/MVP1 advertisement on the shared FFF0 transport,
the existing ABBA status probe and native Hcalory read run first. A validated
Hcalory reply retains its own startup. If neither read identifies the controller,
the alternate HeaterCC initialization can establish ABBA from its status reply.
An undecided candidate can retry that initialization on a later poll; a validated
native Hcalory response ends the alternate ABBA initialization attempts.
No power toggle, level/mode change, guessed PIN packet or generic AA55 clock
command is used to identify the controller.

## Status fields

ABBA status frames begin with `AB BA 11 CC` and have at least 21 bytes.
AirHeaterCC handles `AB BA 24 EC` clock records and `AB BA 04 DC`
auto-start/stop configuration separately; they are not telemetry and must not
complete a pending status request. The fields used by the integration
are:

| Offset | Field | Interpretation |
| --- | --- | --- |
| 4 | Status | `0` off, `1` heating, `2` cooldown, `4` ventilation, `6` standby |
| 5 | Mode | `0` level, `1` temperature, `FF` error |
| 6 | Value | Level, target temperature, or error code when mode is `FF` |
| 8 | Auto start/stop | `1` enabled |
| 9 | Supply voltage | Whole volts |
| 10 | Temperature unit | `0` Celsius, `1` Fahrenheit |
| 11 | Cabin temperature | Raw value minus 30 in Celsius or 22 in Fahrenheit |
| 12-13 | Case temperature | Big-endian unsigned value |
| 14 | Altitude unit | Controller value |
| 15 | High-altitude mode | Controller value |
| 16-17 | Altitude | Big-endian unsigned value |

Cooldown and ventilation are active states: they must not be presented as an
immediate power-off merely because fuel heating has stopped.

## Commands

Commands consist of the command bytes below followed by their additive checksum.

| Action | Bytes before checksum | Evidence-backed behavior |
| --- | --- | --- |
| Status request | `BA AB 04 CC 00 00 00` | Request current status |
| Set clock | `BA AB 05 EA HH MM SS WD` | Local time; `WD` is the JavaScript weekday (`0` = Sunday) |
| Heat toggle | `BA AB 04 BB A1 00 00` | One toggle for start and controlled cooldown |
| Set temperature | `BA AB 04 DB TT 00 00` | `TT` is target temperature |
| Increase setpoint | `BA AB 04 BB A2 00 00` | One step up: level in Level mode, 1 °C in Temperature mode |
| Decrease setpoint | `BA AB 04 BB A3 00 00` | One step down: level in Level mode, 1 °C in Temperature mode |
| Level to temperature | `BA AB 04 BB AD 00 00` | Transition from level mode |
| Temperature to level | `BA AB 04 BB AC 00 00` | Transition from temperature mode |
| Ventilation | `BA AB 04 BB A4 00 00` | Works from standby/off on confirmed hardware |

Commands the builder does not know raise `ValueError`, and nothing is written.
Earlier versions substituted the status request, so an unsupported level, mode
or clock write looked successful while the controller only reported status.

### Captured packets

Captured from a Vevor heater with AirHeaterCC (iPhone BLE capture, effect
confirmed on the controller display). The last byte is the additive checksum.

| Packet | Meaning |
| --- | --- |
| `baab04cc00000035` | Status request (the app sends it about once per second) |
| `baab05ea0f2a040091` | Clock 15:42:04, Sunday (the app repeats it about every 2 s) |
| `baab04bba20000c6` | Setpoint +1 |
| `baab04bba30000c7` | Setpoint −1 |
| `baab04bbad0000d1` | Level to Temperature mode |
| `baab04bbac0000d0` | Temperature to Level mode |

Status replies from the same controller:

| Reply | State |
| --- | --- |
| `abba11cc00000000000d002900160000000000008e` | Off, Level mode, 13 V, cabin 11 °C |
| `abba11cc01000405000c002400d20000000000004e` | Running, Level mode, level 4 |
| `abba11cc01010f05000c002500e20000000000006b` | Running, Temperature mode, target 15 °C |

## Setpoint steps

Level is not set with a single absolute packet. A2/A3 change the active
setpoint by one; the controller limits the value at its own bounds. On the
captured controller the new value often appears only in the second status reply
after a step (about 1–2 s). Sending all steps back to back can therefore
overshoot or stop early.

The integration sends one step at a time and confirms each one before the next:

1. Make sure the controller reports Level mode (byte 5); switch with `AC` if needed.
2. Read a fresh status reply. Its byte 6 is the starting level only if the
   received `AB BA 11 CC` frame reports Level mode (byte 5 = `00`). A cached
   level is never used: the controller picks the level itself after a mode
   change, and a fault reply (byte 5 = `FF`) leaves the previously parsed mode
   and level in place.
   Byte 6 must also be a supported level (1–6); a reply with 0, as sent while
   the heater is off, or 255 ends the request without a step.
3. Send one A2 or A3 step. The step counts as confirmed only when a received
   `AB BA 11 CC` frame reports `00` in byte 5 and the expected level in byte 6.
4. If the step's own reply still shows the old level, wait about 0.7 s and read
   status again, up to two times.
5. If the step is still unconfirmed, stop and log a warning. Sending another
   step could overshoot if the controller applies the first one late. This
   also ends a request at a controller limit below the requested level.

A request equal to the reported level sends nothing. Controller level counts can
vary; documentation must not claim a universal six-level ABBA range.

## Mode changes

`AD` (Level to Temperature) and `AC` (Temperature to Level) are transitions. On
the captured controller:

- Temperature to Level: the controller chooses the level itself (observed 5 to 3).
- Level to Temperature: the controller restores the last used target temperature.

The integration never assumes the new setpoint and reads it from status.

## Target temperature range

In Temperature mode the captured controller accepts targets from 5 to 40 °C: a
`DB` write of 4 °C is reported back as 5 °C. The integration clamps to 5–40 °C
(41–104 °F when the controller uses Fahrenheit) before sending `DB`, and sends
nothing when the reported target already matches.

## Detection

The FFF0 service supports the legacy FFF1/FFF2 pair and the hybrid
FFE0-notify/FFE1-write pair. AirHeaterPro 1.1.4 enumerates FFF0, selects FFE1 as
a writer and subscribes to characteristics advertising notify. It uses the
same ABBA clock and status commands on the selected transport. Home Assistant
requires a parsed ABBA status before setup completes. The separate AA-family
layout with an FFE0 service and a combined FFE1 characteristic is unchanged.

## Target units and toggle controls

The `DB` target command is `BA AB 04 DB target 00 unit checksum`, where unit is
0 for Celsius and 1 for Fahrenheit. The received target is retained in that
native unit. Auto Start/Stop uses the app's `A6` toggle; Home Assistant checks
the current state before issuing a desired-state switch action.

## CY-5004 mode-change limitation

Live testing by stefanr09 in [issue #156](https://github.com/Spettacolo83/homeassistant-diesel-heater/issues/156#issuecomment-6586788001)
found that the CY-5004 controller used with AirHeaterCC accepts AC/AD mode changes
while Running, but ignores them in Standby and Cooldown. This is a reported
limitation of that controller; it is not imposed on every ABBA model.

Home Assistant confirms mode changes from the reported mode, rather than treating
any status reply as acceptance. If the requested mode is not confirmed, dependent
burn-off level/target writes are stopped. A mode request does not automatically
start the heater. The same hardware report confirms that DB temperature writes
work in both Level and Temperature modes; this does not change which temperature
controls the climate entity exposes.

## Shared FFF0 advertisement identity

The short six-byte `ECB…` manufacturer record is a legacy Hcalory MVP1 hint,
not a unique protocol identifier. The CY-5004 report in [issue #156](https://github.com/Spettacolo83/homeassistant-diesel-heater/issues/156#issuecomment-6607383808)
shows that excluding only the full `Heater<PIN>-<MAC>` name is insufficient.

For that legacy candidate on FFF0, the integration subscribes first and sends
AirHeaterCC's read-only `BA AB 04 CC 00 00 00` status request. A validated ABBA
status selects ABBA even when the advertised name is missing or different.
If no ABBA status arrives, the existing MVP1 query still has to return valid
status before setup completes. Versioned Hcalory advertisements and the dedicated
BD39 transport retain their existing authentication and query paths. No power
or mode command is used for identification.
