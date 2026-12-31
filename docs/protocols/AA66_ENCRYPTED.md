# AA66 Encrypted Protocol

**Integration mode:** 4
**Controller app evidence:** AirHeaterBLE encrypted parser and XOR routine

## Transport and encryption

Encrypted AA66 uses the AA-family FFE0/FFE1 transport and sends 48-byte status
notifications. Every byte is XORed with the repeating ASCII key `password`.
The integration decrypts before checking its inner `AA 66` header. Commands
remain the normal unencrypted eight-byte AA55 packets.

## Decrypted status frame

| Offset | Field | Interpretation |
| --- | --- | --- |
| 0-1 | Header | `AA 66` after decryption |
| 3 | Running state | Controller state value |
| 5 | Running step | Controller step value |
| 6-7 | Altitude | Big-endian unsigned value, divided by 10 |
| 8 | Running mode | Controller mode value |
| 9 | Target temperature | Converted from Fahrenheit when the effective unit is Fahrenheit |
| 10 | Level | Controller value, clamped to 1-10 |
| 11-12 | Supply voltage | Big-endian unsigned value, divided by 10 |
| 13-14 | Case temperature | Big-endian signed 16-bit value |
| 17 | Four-level marker | 0xF0 on supported controllers |
| 19-20 | Device time | Big-endian minutes since midnight |
| 21-25 | Timer | Big-endian start and duration minutes, then enable flag |
| 26 | Language | `0` English, `1` Chinese, `2` Russian, `3` Silent, `4` German, `5` Turkish, `6` Korean |
| 27 | Temperature unit | `0` Celsius, `1` Fahrenheit |
| 28 | Tank volume | Controller value |
| 29 | Pump type / RF433 | `20` RF433 off, `21` RF433 on, otherwise pump type |
| 30 | Altitude unit | Controller value |
| 31 | Automatic start/stop | `0` off, `1` on, `255` unsupported |
| 32-33 | Cabin temperature | Big-endian signed value, divided by 10 |
| 34 | Heater offset | Signed 8-bit value |
| 35 | Error code | AA66 encrypted error position |
| 36 | Backlight | Controller brightness value |
| 37-39 | CO | Presence flag and big-endian ppm value |
| 40-43 | Part number | Little-endian unsigned value rendered as hexadecimal |
| 44 | Motherboard version | Controller value |

AirHeaterBLE 2.2.000 limits controllers with the four-level marker to levels
1–4. Motherboard version 6 (TWX) takes precedence and supports levels 1–5.
Version 5 exposes Max Heat, selected using command 2 with argument 4 while
the heater is on.

Some faulty controllers report the temperature-unit byte incorrectly. The
integration's Force Celsius / Force Fahrenheit option is deliberately applied
before parsing byte 9, so the target-temperature conversion uses the selected
unit at the protocol boundary.

## Optional hardware

The AirHeaterBLE 1.2.0 status reader keeps byte 31 as a number. Its
heater-settings screen checks for `255` before offering the Auto Start/Stop
control. The integration preserves this distinction and offers the control for
controllers reporting `0` or `1`. A supported control is usable in Temperature
mode. Sunster 2.2.000 checks byte 37 for `1` before displaying CO. A confirmed
CO probe still reports a valid reading when its concentration is zero.

## Commands and detection

AA66 encrypted controllers use the AA-family command envelope in
[AA55](AA55.md). The integration selects this mode only when decrypting a
48-byte notification produces a valid `AA 66` status frame.

## Packed display settings

AirHeaterBLE 2.2.000 shares these settings with extended AA55. Language (26),
temperature unit (27), and altitude unit (30) use the low nibble as value and
the high nibble as capability (15 means not writable). A fixed Fahrenheit
unit still determines target encoding; measured temperatures stay Celsius.
Backlight uses the separate AA Off=255 or encoded Off=200 tables documented
in [extended AA55](AA55_ENCRYPTED.md#display-settings-airheaterble-22000),
not CBFF's Off=0 table.
