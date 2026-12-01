# FDIK A5.0 six-byte AA55 protocol

[Menno000's protocol notes](https://github.com/Menno000/fdik_heater/blob/main/PROTOCOL.md)
document FDIK A5.0 unit Heater5025, the Android app package
com.xie.parkingheater 1.0.1, and physical standby and button-reply captures.
The integration replays those captures in tests. Other documented status
values are covered using synthetic frames.

## Setup

Add the heater by its Bluetooth MAC address. Disconnect the phone app first
because this controller accepts a single Bluetooth connection. The heater's
advertised name ends in a machine code. The six-byte commands have no PIN field.
The integration subscribes to FFF1 notifications and writes to FFF2 within
service FFF0. It requires a checksum-valid AA55BD status response before
identifying the controller as FDIK.

## Controls and sensors

- Power reads fresh status before issuing the app's toggle. It checks for the
  requested state afterward without repeating the toggle. During cooldown,
  Power shows Off. The controller must reach standby before a start request
  can succeed.
- Level Up and Level Down send the app's relative adjustment commands. Their
  effect depends on the controller's selected heating mode.
- Select Level Mode and Select Temperature Mode send the app's two mode
  selection commands. Solicited DD reports provide level, Celsius target and heating mode.
- The status reply provides the running step, interior temperature, and supply
  voltage. Standby, heating, cooldown, and ventilation come from the app's
  state decoder.

| Function | Frame |
| --- | --- |
| Read status | AA 55 02 CC 00 CD |
| Toggle power | AA 55 03 BB 01 BE |
| Increase | AA 55 03 BB 02 BF |
| Decrease | AA 55 03 BB 03 C0 |
| Select Level Mode | AA 55 03 BB 05 C2 |
| Select Temperature Mode | AA 55 03 BB 06 C3 |

[Menno000's follow-up hardware captures and Parking Heater APK receive-handler
trace](https://github.com/Spettacolo83/homeassistant-diesel-heater/issues/165#issuecomment-7308398947)
established the alternating BD/DD reports, the immediate DD command echo and
the ED fault mapping. BD alone is normal during cooldown. The app reports
room temperature only. The original Heater5798 still has no confirmed FDIK
capture. See [Menno000's v0.2.0 release](https://github.com/Menno000/fdik_heater/releases/tag/v0.2.0).
