# MaXpeedingRods Bluetooth heater

Diesel Heater discovers the MaXpeedingRods controller that advertises product ID
`vmdizama`. The product ID identifies the controller even when the retail model
name is different. Other MaXpeedingRods product IDs still need verification.

The [MXR-3M controller teardown](https://github.com/flip555/mxr-parking-heater/wiki/Controller)
links this product ID to one controller variant. The original
[MXR-1F, MXR-2Y, and MXR-3M family filing](https://fccid.io/2A7E9-MXR/Attestation-Statements/Model-family-declaration-5953266)
groups the original revisions under one radio design. The exact controller
product ID for each retail revision still needs confirmation.

The [8 kW all-in-one listing](https://www.maxpeedingrods.com/product/diesel-air-heater-8kw-12v-bluetooth-app-control-lcd-all-in-one-for-car-rv.html)
(item `300800001285`) uses the AH-WS3M-B8 gallery. The
[AH-WS3M-B8 installation manual](https://m.media-amazon.com/images/I/C13Tn2A8UEL.pdf#page=17)
points to the Booyood app and shows a `BYD-` Bluetooth name. Diesel Heater
already discovers that prefix and matches the tested Booyood AA55 and FEAA
command formats. The exact retail unit still needs a hardware test.

Add the discovered heater under **Settings → Devices & services**. A classic
A201 controller can try local enrollment when it advertises as unbound in pairing
mode. For an already bound controller, provide its existing device ID and local
key, plus the secondary key if one was issued. Close the phone app during setup
so Home Assistant can connect. Home Assistant stores these credentials privately.

Discovery, authentication, status, and commands all use Bluetooth. Home
Assistant can connect directly or through an ESPHome Bluetooth proxy. There is
no cloud dependency or second integration.

| Feature | Controller behavior |
| --- | --- |
| Power | On/off through the climate entity |
| Target temperature | Whole degrees Celsius, 0–40 |
| Running mode | Manual or Thermostat |
| Heat level | Manual mode accepts levels 1–3. Levels 4–5 may appear in status |
| Heat exchanger temperature | Separate sensor. This is the temperature inside the heater |

The Bluetooth mapping comes from Andybell007-creator's [product schema and
hardware test](https://github.com/ha-tuya-ble/ha_tuya_ble/pull/358) and the
[MCU trace](https://github.com/flip555/mxr-parking-heater/blob/31799dca804bf0b9d6e956bfa1fba4501f406bb6/docs/protocol-tuya.md).
The MaXpeedingRods app's BLE encoder confirms how the product schema becomes
datapoint bytes. Published hardware logs confirm power and Celsius target
control. The native Diesel Heater implementation has simulated coverage for
both supported GATT layouts and still needs a physical test, including local
enrollment, mode changes, and level changes in Manual mode.

The Tuya BLE framing and session reference is [ha-tuya-ble](https://github.com/ha-tuya-ble/ha_tuya_ble),
copyright 2023 PlusPlus-ua and other committers, under the [MIT license](https://github.com/ha-tuya-ble/ha_tuya_ble/blob/main/LICENSE).
