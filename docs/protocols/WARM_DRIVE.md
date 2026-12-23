# Warm Drive Protocol

**Controller identity:** exact advertised name `Air Heater`
**Controller app evidence:** Warm Drive Android application, version `1.0.3`
**Known hardware:** MUDIRO M-5S / M-5S EVO-H controller

## Scope and identification

Warm Drive is a distinct controller family. It is not inferred from the shared
FFF0 service alone. The integration offers this path only when the controller
advertises the exact local name `Air Heater` and, after connecting, exposes:

| Direction | Characteristic |
| --- | --- |
| Write | `0000FFF1-0000-1000-8000-00805F9B34FB` |
| Notify | `0000FFF2-0000-1000-8000-00805F9B34FB` |

The 16-byte manufacturer record identifies the controller type: byte 4 value
`1` is an air controller; another value is a water controller. The app uses
the same distinction to choose its air or water interface.

## Controller code

Warm Drive uses a numeric controller code in its `5C` session exchange. The
factory/master value in the app is `100000000` (`05 F5 E1 00`). A controller
with a changed code requires that numeric code in the integration's PIN field.

The app does not derive the controller code from the Bluetooth MAC address. It
uses the MAC address only to identify the controller and store its locally saved
code.

## Frames

The app writes a `29 0D` envelope with a Modbus CRC16. The initial `5C`
request includes an adjusted Unix timestamp and the four-byte big-endian
numeric controller code.

| Exchange | Purpose |
| --- | --- |
| `5C 16` | Controller information, type, temperature range, and code |
| `29 0D FF` / `A5` | Initial run settings, including run type, target, and altitude |
| `5D` | Board information, including temperature and altitude units |
| `5A 25` | 39-byte live status frame |

Temperature values on the wire are Celsius. Warm Drive converts Celsius to
Fahrenheit only for display.

## Air-controller level control

The air-controller app has no separate gear command. In manual mode it
uses the `A5 09 01 51` control write with a target-temperature ladder:

| Home Assistant level | Native target |
| --- | --- |
| 1 through 10 | 8, 11, 14, 17, 20, 23, 26, 29, 32, 35 °C |

The integration exposes Heater Level only for a verified Warm Drive air
controller and sends this same manual-mode target mapping. Water controllers
do not expose this control because the Warm Drive app uses a separate water
interface rather than this 1-10 ladder.

## Configuration

The app reads the 24-byte `5C 16` controller configuration and writes its
editable portion back as a `26 12` frame. The integration preserves every
cached field and changes only the requested value, followed by the app's
trailing `01` and CRC16/MODBUS checksum.

| `5C 16` byte | App setting | Home Assistant entity |
| --- | --- | --- |
| 13 | Work mode: `1` normal / `2` Max Heat | Max Heat switch |
| 14 | Auto Start/Stop: `0` off / `1` on | Auto Start/Stop switch |
| 15 | Tank capacity: 5, 7, 9, 10, 15, or 20 L | Tank Volume select |
| 16 | Pump flow: 16, 22, 28, or 32 mL | Pump Flow select |

Auto Start/Stop is editable only while the controller is in Temperature mode,
matching the app.

## Exposed telemetry

All verified Warm Drive controllers expose controller-reported Motor Speed and
Fire Temperature. Water controllers additionally expose Hot Water Temperature
and Water Temperature. The integration does not create CO, independent
pump/fan/glow state, timer, or time-sync entities for this family because the
Warm Drive app does not provide those capabilities through this protocol.

The status frame also contains controller state, supply voltage, current level,
target temperature, remaining fuel, altitude, and other transport fields used
by the established heater entities. Unsupported app fields are not presented
as separate Home Assistant controls.

Other configuration bytes carry controller calibration such as fuel selection,
pump-frequency limits, fan-RPM limits, and glow-plug settings. They remain
manufacturer-app settings. Home Assistant preserves their exact cached values
whenever it writes one of the scoped settings above; it does not expose or
reinterpret them as controls.

## State meanings

The app maps the main controller states as follows:

| Value | Meaning |
| --- | --- |
| 0 | Shutdown |
| 1 | Self-check |
| 2-5 | Running |
| 6-8 | Cooldown |
| 160 | Standby |
| 170 | Cleaning |
| 171 | Ventilation |

A shutdown or cooldown state is not treated as an immediate electrical
power-off.

## Evidence boundary

The Warm Drive facts above are specific to the verified app/controller path.
They do not extend to an arbitrary device sharing FFF0, nor do they change the
separate DZ06 Neo controller support described in
[DZ06 Sunster Neo](../DZ06_SUNSTER_NEO.md).

## Neo transport fallback and initial code confirmation

Sunster Neo 1.1.0 and Warm Drive 1.0.3 `BlueSearchActivity` first subscribe to
FFF2 and write FFF1 under FFF0; their legacy fallback subscribes to FFF1 and
writes FFF2. Both start with the same native configuration read. The legacy
direction is also used by unrelated heaters, so it is selected as Neo only
with an existing Neo/Warm Drive identity, never from the UUID pair alone.
A valid native configuration and runtime status remain required.

During initial setup the 5C16 configuration's returned code (bytes 17–20,
big endian) must match the configured connection code, except for the app's
factory-code case. An invalid code fails startup without caching the settings
as verified. Subsequent metadata reads are separate from this initial check.
The water activity's incomplete APK evidence does not justify changing its
existing startup order or adding unverified water controls.
