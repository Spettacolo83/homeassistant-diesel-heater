# Belief and JP Heater

Diesel Heater supports the six diesel profiles identified by the Belief
parking heater app supplied by Belief and JP Heater. Setup and operation use
Bluetooth directly or through a Home Assistant Bluetooth proxy. The controllers
supported here do not require a PIN.

Select the heater in **Settings → Devices & services → Add integration →
Diesel Heater**. The app's Bluetooth names usually contain `@BLF`. If you
renamed the hardware, enter its Bluetooth address manually and select
**Belief / JP Heater Bluetooth controller**. The integration reads the
controller's product ID before creating any entities.

| Profile | Product IDs | Controls |
| --- | --- | --- |
| Air | 6, 8, 10, 12, 19, 21, 23, 25 | Room temperature, level, ventilation and power |
| Coolant | 2, 4, 14, 16, 17 | Coolant target, level and power |
| CR12 | 28, 29 | Air heat, water heat, combined mode, ventilation and power |
| CR14 | 33, 34, 40 | Adjustment and shutdown of active air heat when supported. Start at the panel |
| CR17 water | 42 | Water temperature and power |
| CR17 variant 2 | 43 | Air or water heat, target temperature and power |

Mode selection in standby prepares the next start. Use the Power switch to
start explicitly. Home Assistant requests the controller's normal shutdown
sequence when you switch it off.

The product mapping comes from the Belief 1.069 and JP Heater 1.074 Android
apps. The newer app has additional cases for IDs 46 and 47 with no fuel type
assigned. IDs 36 and 37 are labeled diesel and lack an operating profile in
the app's main connection path. Legacy controllers may identify their panel
type without identifying the heater. These IDs and legacy panel replies need
additional evidence before they can be used to control a diesel heater.

[Belief Bluetooth guide](https://www.beliefparkingheater.com/downloads/Bluetooth.pdf) ·
[JP Heater technical support](https://jpheater.com/en/technical-support/)

### Identity retry

JP/Belief 1.074 `FirstActivity` retries the read-only modern identity up to
five times at two-second intervals before legacy fallback. The integration
uses that retry on each new session for all six verified diesel profiles.
It does not repeat control writes and does not enable unknown legacy profiles.
