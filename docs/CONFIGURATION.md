# Configuration and entities

[← Back to README](../README.md)

### Add Integration

1. Go to **Settings** → **Devices & Services**
2. Click **"+ Add Integration"**
3. Search for **"Diesel Heater"**
4. The integration will auto-discover nearby heaters, or you can enter the MAC address manually
5. Enter your heater's **controller code** (usually 1234; Hcalory MVP2 factory 0000 is entered as 0; Warm Drive factory code is 100000000)
6. Click **"Submit"**

### Integration Options

After setup, go to the integration's **Configure** button to access these options:

- **Controller code (PIN field)**: Change the numeric controller code used by the active controller. Warm Drive factory/master code is 100000000.
- **Preset Away Temperature**: Target temperature for Away preset (default: 8°C)
- **Preset Comfort Temperature**: Target temperature for Comfort preset (default: 21°C)
- **External Temperature Sensor**: Select an external HA temperature sensor for auto offset adjustment
- **Auto Offset Max**: Maximum offset value when using external sensor (1-9, only shown when external sensor is configured)

### Entities Created

Entities are created **conditionally based on the detected BLE protocol**. Only entities that the protocol supports are created, preventing unsupported entities from showing as "Unavailable".

#### Capability Matrix

The common and extended entity tables below are scoped by this matrix. A controller does not receive an entity merely because another family has one.

| Controller family | Additional controls and entities | Important limits |
|---|---|---|
| AA55 / AA66 | Established air-heater baseline and existing local auto-offset | No encrypted-controller configuration, timer, component bits, or intake/outlet probes |
| AA55 Encrypted | Baseline, Temperature Offset, Backlight, Timer, and Language when the controller reports it | Pump Type, Tank Volume, and unit switches follow the reported controller fields |
| AA66 Encrypted | Baseline, Temperature Offset, Backlight, Timer, Language, Pump Type, Tank Volume, Auto Start/Stop, Temperature Unit, Altitude Unit, and controller-advertised ventilation | Extended telemetry and ventilation are limited to the reported controller fields |
| ABBA / HeaterCC | Baseline, Auto Start/Stop, Temperature Unit, Altitude Unit, High Altitude, and ventilation when the controller supports it | Level changes are relative controller steps; no timer, component bits, or intake/outlet probes |
| CBFF / Sunster | Baseline, extended telemetry, controller-supported Language, Pump Type, Tank Volume, Auto Start/Stop, Temperature Unit, Altitude Unit, controller-advertised ventilation, and CBFF diagnostics | No component bits or intake/outlet probes |
| Hcalory MVP1/MVP2 | Baseline except Altitude, plus Auto Start/Stop, Temperature Unit, and the three-position High Altitude Mode select | No auto-offset, timer, component bits, or intake/outlet probes |
| Webasto Cronus | ThermoConnect Mode, controller-specific temperatures and durations, Continuous Run, and Interlock | Air and water capabilities differ; see the Cronus section below |
| HeatGenie / Boygu | Baseline, Temperature Unit, optional Intake/Outlet Temperature, and Fuel Pump/Fan/Glow Plug binary sensors | No auto-offset, timer, or controller configuration selects |
| FDIK A5.0 | Power, Level Up/Down, heating mode buttons, interior temperature, voltage, running step and protocol | See [FDIK setup and control details](docs/protocols/FDIK.md) |
| Warm Drive / MUDIRO | Established air-heater baseline, Motor Speed, and Fire Temperature; water controllers additionally report Hot Water and Water Temperature | Exact `Air Heater` identity and verified split FFF0 transport only; no CO, component-state bits, timer, or time-sync entity |
| MaXpeedingRods | MaXpeedingRods | [Bluetooth product ID vmdizama](docs/protocols/MaXpeedingRods.md) |

#### Shared Entities

| Platform | Entity | Description |
|----------|--------|-------------|
| Climate | `climate.diesel_heater` | Controller-specific temperature control |
| Switch | `switch.diesel_heater_power` | Simple ON/OFF control |
| Number | `number.diesel_heater_tank_capacity` | Set tank capacity for fuel estimation *(Config)* |
| Sensor | Interior Temperature, Supply Voltage, Protocol | Controller telemetry and detected protocol |
| Sensor | Signal Strength | Last advertisement RSSI, adapter or proxy, and last-seen time *(Diagnostic, disabled by default)* |
| Sensor | Bluetooth connection source | Adapter or ESPHome proxy used by the last established heater connection *(Diagnostic)* |
| Binary Sensor | Active, Connected | Heater activity and BLE connection *(Diagnostic)* |

#### Established Air-Heater Entities (AA55, AA66, ABBA, CBFF, Hcalory, HeatGenie, Warm Drive)

| Platform | Entity | Description |
|----------|--------|-------------|
| Fan | `fan.diesel_heater_heater_level` | Level control in Level mode |
| Select | `select.diesel_heater_running_mode` | Level and Temperature modes; ABBA and controller-advertised AA66 controllers also offer ventilation |
| Number | Level, Target Temperature | Values and ranges reported by the active controller |
| Switch | `switch.diesel_heater_automatic_burnoff` | Enable automatic soot burn-off (in-run, dirty HA Off, deferred external Off; off by default) *(Config)* |
| Number | `number.diesel_heater_burnoff_duration` | Burn-off duration in minutes (1-30, default 10) *(Config)* |
| Number | `number.diesel_heater_burnoff_after_cycles` | In-run burn-off after N controller heat cycles (0 = off) *(Config)* |
| Number | `number.diesel_heater_burnoff_after_hours` | In-run burn-off after N RUNNING hours (0 = off) *(Config)* |
| Button | Sync Time, Reset Estimated Fuel Remaining | Sync Time uses the app-defined clock path for AA55/AA66, ABBA, CBFF, nonlegacy Hcalory, HeatGenie, and Cronus; fuel reset is local *(Config)* |
| Button | `button.diesel_heater_power_off_now` | Skip burn-off and power off immediately |
| Button | `button.diesel_heater_run_burnoff` | Run max-power burn-off without shutting down *(Config)* |
| Sensor | Case Temperature, Error Code, Running Step/Mode, Set Level | Air-heater status fields |
| Sensor | Estimated Fuel, Runtime, and History | Locally computed tracking |
| Sensor | Burn-off Remaining | Seconds remaining in the current burn-off cycle *(Diagnostic)* |
| Sensor | Heat Cycles Since Burn-off | Controller heat cycles since the last successful burn-off *(Diagnostic)* |
| Sensor | Heat Hours Since Burn-off | RUNNING hours since the last successful burn-off *(Diagnostic)* |
| Binary Sensor | Problem | Controller error condition *(Diagnostic)* |
| Binary Sensor | Burn-off Active | Whether a max-power burn-off cycle is running *(Diagnostic)* |
| Binary Sensor | Burn-off Pending | Next RUNNING start will run in-run burn-off *(Diagnostic)* |

#### Warm Drive / MUDIRO Telemetry

| Platform | Entity | Description |
|----------|--------|-------------|
| Sensor | Motor Speed, Fire Temperature | Controller-reported telemetry for every verified Warm Drive controller |
| Sensor | Hot Water Temperature, Water Temperature | Created only for a Warm Drive controller identified as water type |

#### HeatGenie-only Telemetry

| Platform | Entity | Description |
|----------|--------|-------------|
| Sensor | Intake Temperature, Outlet Temperature | Created only when the controller reports each supported probe |
| Binary Sensor | Fuel Pump, Fan, Glow Plug | Independent state bits from the HeatGenie status register |

#### Webasto Cronus Entities

| Platform | Entity | Description |
|----------|--------|-------------|
| Select | Mode | Air controllers: Heating, Ventilation, Boost, and Eco |
| Sensor | Mode | Water-controller telemetry (read-only) |
| Sensor | External Temperature, Coolant Temperature, Configured/Maximum Run Duration | ThermoConnect record values |
| Sensor | Air Pressure | Air-controller telemetry |
| Binary Sensor | Continuous Run, Interlock | ThermoConnect controller status |

Cronus air controllers additionally expose a level in Ventilation mode and a target temperature in Heating, Boost, and Eco modes. Cronus water controllers report their mode as read-only telemetry and do not expose an air level or air setpoint. Both controller types create local fuel and runtime estimates only after a matching installed-model profile is selected in integration options; these are estimates, not controller telemetry. Cronus does not create generic running-step/mode, case-temperature, error, altitude, fan-level, preset, sync-time, or fuel-reset entities.

#### Extended Entities (AA55 Encrypted, AA66 Encrypted, CBFF)

| Platform | Entity | Description |
|----------|--------|-------------|
| Number | Temperature Offset | Temperature offset (-9 to +9) *(Config)* |
| Select | Backlight | Display backlight brightness (Off, 1-10, 20-100) *(Config)* |
| Sensor | Raw Interior Temperature, Heater Offset, CO (ppm) | Extended protocol sensors |

#### Config Entities (AA66 Encrypted, CBFF)

| Platform | Entity | Description |
|----------|--------|-------------|
| Select | Language, Pump Type, Tank Volume | Heater configuration selects *(Config)* |

#### Unit, Timer, and Auto Entities

| Platform | Entity | Description |
|----------|--------|-------------|
| Switch | Auto Start/Stop | AA66 Encrypted, ABBA, CBFF, and Hcalory |
| Switch | Temperature Unit | AA66 Encrypted, ABBA, CBFF, Hcalory, and HeatGenie |
| Switch | Altitude Unit | AA66 Encrypted, ABBA, and CBFF |
| Switch | Timer | AA55 Encrypted and AA66 Encrypted |
| Select | High Altitude Mode | Hcalory MVP2 three-position controller setting |
| Binary Sensor | Auto Start/Stop | AA66 Encrypted, ABBA, and CBFF |

#### CBFF-only Entities (Sunster)

| Platform | Entity | Description |
|----------|--------|-------------|
| Sensor | HW/SW Version, Remaining Run Time, Startup/Shutdown Temp Diff | CBFF-specific sensors |

#### ABBA-only Entities (HeaterCC)

| Platform | Entity | Description |
|----------|--------|-------------|
| Switch | High Altitude | High altitude mode toggle |

> Entities marked *(Diagnostic)* appear in the Diagnostic section of the device page.
> Entities marked *(Config)* appear in the Configuration section.
