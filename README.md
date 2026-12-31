<p align="center">
  <img src="https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/logo@2x.png" alt="Diesel Heater" height="120"/>
</p>

<h1 align="center">Diesel Heater - Home Assistant Integration</h1>

<p align="center">
  <a href="https://github.com/hacs/integration"><img src="https://img.shields.io/badge/HACS-Custom-41BDF5.svg" alt="HACS"></a>
  <a href="https://github.com/Spettacolo83/homeassistant-diesel-heater/releases"><img src="https://img.shields.io/github/release/Spettacolo83/homeassistant-diesel-heater.svg" alt="GitHub release"></a>
  <a href="https://github.com/Spettacolo83/homeassistant-diesel-heater/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Spettacolo83/homeassistant-diesel-heater.svg" alt="License"></a>
</p>

> This is a maintained fork of the original [homeassistant-vevor-heater](https://github.com/MSDATDE/homeassistant-vevor-heater) by [@MSDATDE](https://github.com/MSDATDE), enhanced with HACS 2.0+ compatibility, multi-brand support, and additional improvements.

Control supported diesel air and water heaters from Home Assistant via Bluetooth. The integration supports AirHeaterBLE (AA55/AA66), AirHeaterCC (ABBA), Sunster (CBFF), Hcalory (MVP1, MVP2, MVP1_2, MVP1_3, MVP2_2, MVP2_3, MVP3, MVP3_2, MVP3_3), HeatGenie/Boygu, Warm Drive/MUDIRO, Webasto ThermoConnect Cronus, FDIK A5.0, Belief/JP, and MaXpeedingRods controllers.

## Features

- 🌡️ **Climate Entity** - Controller-specific temperature control
- 🔥 **Heater Level Control** - Adjust heating power where the controller exposes a level
- ⚙️ **Mode Selection** - Select the modes supported by the detected controller
- 📊 **Protocol-backed Sensors** - Monitor the values supplied by the controller
- ⛽ **Fuel Consumption Tracking** - Local estimates for the established air-heater protocols
  - Hourly consumption rate (L/h) - local estimate, not a measured pump reading
  - Daily consumption (L) - automatically resets at midnight
  - Total consumption (L) - lifetime tracking
- 🔌 **Bluetooth LE** - Direct local connection, no cloud required
- ⚡ **Real-time Updates** - 15-second polling interval, 5 seconds for Hcalory
- 💾 **Data Persistence** - Fuel consumption data saved across restarts
- 🌐 **Multi-Protocol Support** - Protocol-specific coverage for the supported controller families
- 🛠️ **Conditional Controls** - Configuration, calibration, timers, and unit settings are created only when supported by the active protocol
- 🛠️ **Configuration Settings** - AirHeaterBLE-like settings:
  - Language, Temperature Unit, Altitude Unit
  - Tank Volume, Pump Type, Temperature Offset
- 🌡️ **Auto Temperature Offset** - Automatic offset adjustment using external temperature sensor
- ⏰ **Time Sync** - Synchronize heater clock with Home Assistant
- 🔥 **Burn-off** - Run at max power to burn soot: on dirty HA Off, in-run after hours/cycles, or deferred after LCD Off

## Table of Contents

- [Features](#features)
- [Supported Devices](#supported-devices)
- [Screenshots](#screenshots)
- [Installation](#installation)
- [Troubleshooting](#troubleshooting) ⚠️
- [Finding Your Heater's MAC Address](#finding-your-heaters-mac-address)
- [Configuration](#configuration)
- [Dashboard Cards](#dashboard-cards)
- [Protocol Details](#protocol-details)
- [Changelog](#changelog)
- [Contributing](#contributing)
- [Support](#support)

## Supported Devices

This integration supports **multiple protocols** and has been tested with various diesel heaters:

### Supported Protocols

| Protocol | Apps | Notes |
|----------|------|-------|
| AA55 Unencrypted | AirHeaterBLE, Booyood | Original Vevor protocol |
| AA55 Encrypted | AirHeaterBLE | XOR encrypted variant |
| AA66 Unencrypted | AirHeaterBLE | 20-byte variant |
| AA66 Encrypted | AirHeaterBLE | XOR encrypted; Celsius telemetry, selectable display unit |
| ABBA | AirHeaterCC | Different command structure |
| CBFF/FEAA | Sunster | Double XOR encryption variant |
| Hcalory MVP1/MVP2 | Hcalory | Hcalory controller variants, including HBU1S |
| HeatGenie / Boygu | Heat Genie | Register protocol with optional probes and component state bits |
| FDIK A5.0 | Parking Heater | [Six-byte AA55 controls and status](docs/protocols/FDIK.md) |
| Webasto Cronus | ThermoConnect | Record protocol for air and water controllers |
| Warm Drive / MUDIRO | Warm Drive | Exact `Air Heater` identity; air and water variants |
| MaXpeedingRods | MaXpeedingRods | [Bluetooth product ID vmdizama](docs/protocols/MaXpeedingRods.md) |
| Belief / JP Heater | Belief parking heater | [Diesel air, coolant and combi profiles](docs/protocols/Belief-JP.md) |

ABBA, CBFF, and Hcalory protocols are used by various heater brands. Warm Drive support is intentionally narrower: it applies only to controllers advertising the exact `Air Heater` identity and using the verified split FFF0 transport. If you own a heater that uses one of these families, please check the [Issues](https://github.com/Spettacolo83/homeassistant-diesel-heater/issues), beta test, and report any problems.

### Bluetooth Service UUIDs

- **FFE0** Service: `0000ffe0-0000-1000-8000-00805f9b34fb` (AA55/AA66 heaters)
- **FFF0** Service: `0000fff0-0000-1000-8000-00805f9b34fb` (ABBA/HeaterCC, CBFF/Sunster, Hcalory MVP1, Warm Drive)
- **BD39** Service: `0000bd39-0000-1000-8000-00805f9b34fb` (Hcalory MVP2 heaters like HBU1S)
- **181A** Service: `0000181a-0000-1000-8000-00805f9b34fb` (HeatGenie/Boygu; characteristic direction is verified after connecting)
- **Cronus** characteristics: notify `4229d528-33d0-4aa7-9af1-00b03fc128f9`, write `2ed964d9-1371-45ee-a84b-1d134d5ce7b7`

### Tested Heaters

- Vevor Diesel Heater (various models)
- BYD Diesel Heaters
- HeaterCC compatible heaters
- Sunster TB10Pro WiFi
- Hcalory HBU1S and similar models
- HeatGenie/Boygu controllers
- Webasto ThermoConnect Cronus Smart controllers
- MUDIRO M-5S EVO-H and controllers using the Warm Drive app with the verified `Air Heater` identity
- Generic heaters whose BLE transport and status protocol match a supported family

## Screenshots

### Fuel Consumption Sensors
Monitor locally estimated fuel consumption for the established air-heater protocols:

![Fuel Consumption Sensors](https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/fuel-consumption-sensors.png)

For **Webasto Cronus Smart** controllers, the mobile protocol reports whether the controller is connected to an air or water heater, but does not report the attached heater model. Fuel-tracking entities are therefore disabled until the installed model is selected in the integration options. The available diesel profiles are Air Top Evo 40/55 and Thermo Top Evo 4/5 kW. Ventilation is tracked as zero fuel use; heating is an estimate from the model's documented modulation range, with the air-heater Boost and Eco modes using their documented mode behavior.

On **Sunster Neo** and **Warm Drive** controllers, the estimate uses live pump frequency when the controller reports it. If that field stays at zero, the estimate maps the live fan speed across the controller's configured minimum and maximum pump and fan ranges. That fan-speed figure is an estimate, not a pump measurement. It is on by default and can be turned off under **Configure → Fuel estimates**.

### Heater Controls
Full control over your heater including temperature, level, and mode selection:

![Heater Controls](https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/heater-controls.png)

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Go to "Integrations"
3. Click the three dots menu → "Custom repositories"
4. Add this repository: `https://github.com/Spettacolo83/homeassistant-diesel-heater`
5. Category: "Integration"
6. Click "Add"
7. Search for "Diesel Heater" and install
8. Restart Home Assistant

### Manual Installation

1. Download the latest release from [GitHub](https://github.com/Spettacolo83/homeassistant-diesel-heater/releases)
2. Copy the `custom_components/diesel_heater` folder to your Home Assistant's `custom_components` directory
3. Restart Home Assistant

## Troubleshooting

### Heater Not Found / Connection Issues

**1. Disconnect the controller app first!**
> Close or disconnect the mobile controller app if it is actively connected. Controller behavior varies: do not remove a system Bluetooth pairing unless that controller's app or manual specifically requires it.
- Close the app completely
- Wait for the controller to resume advertising
- Try adding the integration again

**2. Bluetooth Proxy Connection Limits**
> ESPHome Bluetooth proxies have a maximum of **3-7 simultaneous connections** (varies by ESP32 model).
- Check how many BLE devices are using your proxy
- Consider adding a dedicated ESP32 proxy for the heater
- Or use a USB Bluetooth dongle directly on your HA server

**3. Raspberry Pi 4 Internal Bluetooth Issues**
> The built-in Bluetooth on RPi4 can be unreliable for BLE devices.
- **Recommended**: Use an external USB Bluetooth 5.0 dongle
- **Alternative**: Use an ESPHome Bluetooth proxy (ESP32)
- Disable the internal Bluetooth if using external adapter:
  ```
  # Add to /boot/config.txt
  dtoverlay=disable-bt
  ```

**4. Other Integrations Interfering**
> Some integrations scan for Bluetooth devices aggressively.
- Check if you have other BLE integrations running
- The Bluetooth Integration's passive scanning can cause conflicts
- Try disabling other BLE integrations temporarily to test

**5. Distance and Obstacles**
> Bluetooth LE has limited range, especially through walls.
- Move your Bluetooth adapter/proxy closer to the heater
- ESP32 proxies can be placed near the heater with power over USB
- Metal surfaces and water (including bodies) block BLE signals

### Connection Drops / "Unavailable" Status

**1. Stale Data Tolerance**
> The integration keeps sensor values for 3 polling cycles before showing unavailable.
- Brief disconnections won't affect your automations
- If unavailable persists, check the issues above

**2. Automatic Bluetooth recovery**
> After repeated failed polls, the integration can reset the local USB or built-in adapter that actually served the heater, or restart the matching ESPHome proxy when that proxy exposes a unique restart button.
- **Automatically recover Bluetooth connection** is off by default
- Turn it on in the heater's Bluetooth settings if you want recovery for the local adapter or the matching ESPHome proxy
- A proxy restart can briefly disconnect the proxy's other Bluetooth devices
- The **Bluetooth connection source** sensor shows which adapter or proxy last connected
- **Bluetooth source** defaults to **Auto**, so Home Assistant chooses the path. Pick one adapter or proxy to keep that heater on it. Each choice shows the adapter name and its area

**3. Enable Debug Logging**
> Add this to your `configuration.yaml` to see detailed connection logs:
```yaml
logger:
  default: info
  logs:
    custom_components.diesel_heater: debug
    diesel_heater_ble: debug
```

### Temperature Not Changing

**1. Check Running Mode**
> Temperature control only works in **Temperature Mode**.
- Use `select.diesel_heater_running_mode` to switch to "Temperature Mode"
- In "Level Mode", the heater uses fixed power levels instead

**2. Protocol Compatibility**
> Temperature encoding differs by controller family.
- AA66 encrypted and HeatGenie report measured temperatures in Celsius even when their displays use Fahrenheit.
- ABBA and Hcalory can report native Fahrenheit; entity units follow validated controller status.
- If issues persist, check the logs for "protocol" messages

### Burn-off

> **Tested only on AA55 Encrypted.** Burn-off has been verified only on heaters that use the AA55 encrypted protocol (AirHeaterBLE). It has not been tested on other protocols.

When enabled (`switch.*_automatic_burnoff`, off by default), the integration runs the heater at **maximum power** for a configurable duration (default 10 minutes) to burn off soot, then restores the previous heating mode and setpoint.

Burn-off is **off by default**. Timing is unified across modes:

- **HA Off while dirty and heating** (climate, power switch, or fan): max power, restore, then the real power-off. A clean Off (just finished a burn-off, or never heated) powers off immediately. Skip with **Power Off Now**, or tap Off during an in-progress cycle.
- **In-run** (optional): after `number.*_burnoff_after_hours` of RUNNING time and/or `number.*_burnoff_after_cycles` controller heat cycles (leave-heating while still ON, e.g. Auto Start/Stop). Starts only on an established **RUNNING** step (`shutdown_after` is false). Both thresholds default to **0** (disabled).
- **LCD/controller power Off while heating or in cooldown**: Home Assistant cannot intercept that Off. It sets pending and runs in-run burn-off on the **next** RUNNING start (LCD or HA). Off from Auto Start/Stop idle (ON + standby) does not set pending. It does not re-ignite while the heater is off.

Diagnostics `Heat Cycles Since Burn-off` and `Heat Hours Since Burn-off` show load since the last successful cycle. `Burn-off Pending` is on when the next RUNNING start will burn.

- Auto Start/Stop idle (ON + standby) still goes straight to power-off and must not re-ignite at Level 10
- Turning the heater back on in Home Assistant during burn-off cancels the delayed off and restores the previous mode
- Off during burn-off skips remaining time, restores the previous mode, and powers off
- Disabling `switch.*_automatic_burnoff` during a cycle restores the previous mode and keeps heating; it also clears a deferred pending start
- If the physical controller or ECU Auto Start/Stop shuts the heater down **while burn-off is already running**, Home Assistant cancels the cycle and does **not** send another off. Restore is deferred until cooldown ends (or the next HA turn-on). An abort near the end of the timer still counts as a successful clean. An early in-run abort retries once; a second abort skips further hours/cycles in-run until the next successful cycle (LCD Off pending and dirty HA Off still run)
- After a Home Assistant restart, burn-off waits for a live ECU status before completing: it re-applies max power if still heating, or defers restore if the ECU already stopped
- **Limitation:** Home Assistant cannot intercept an external power-off already in progress (LCD or ECU, from heating or cooldown). That Off is deferred to the next RUNNING start. ON + standby does not set pending. The LCD is not locked during an HA burn-off; it can still change level/mode or start cooldown

## Finding Your Heater's MAC Address

Before adding the integration, you need to find your heater's Bluetooth MAC address:

1. Install Python dependencies:
   ```bash
   pip install bleak
   ```

2. Run the finder script (included in this repo):
   ```bash
   python3 find_heater.py before
   ```

3. **Close the Vevor app** if it's running

4. Open the Vevor app and **connect** to your heater

5. Run the finder script again:
   ```bash
   python3 find_heater.py after
   ```

6. The device that **disappeared** is your heater! Note its MAC address (e.g., `69:96:19:04:59:9B`)

## Configuration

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

## Dashboard Cards

### Recommended Setup

These examples apply to the established air-heater protocols. For Cronus, use its Mode select and the entities created for the detected air or water controller.

Create a nice dashboard with these cards:

1. **Climate Card** - For temperature control
   ```yaml
   type: thermostat
   entity: climate.diesel_heater
   ```

2. **Mode Selector** - To switch modes
   ```yaml
   type: entities
   entities:
     - entity: select.diesel_heater_running_mode
   ```

3. **Heater Level Control** - For manual power control
   ```yaml
   type: entities
   entities:
     - entity: fan.diesel_heater_heater_level
   ```

4. **Sensor Overview**
   ```yaml
   type: entities
   title: Heater Status
   entities:
     - entity: sensor.diesel_heater_interior_temperature
     - entity: sensor.diesel_heater_case_temperature
     - entity: sensor.diesel_heater_supply_voltage
     - entity: binary_sensor.diesel_heater_active
   ```

### Fuel Consumption History Graph

Replace the example entity IDs below with your heater's actual entity IDs. Imported daily history uses diesel_heater:<heater_mac_without_colons>_daily_fuel_consumed; select that statistic to graph days imported from storage.

The integration automatically imports daily fuel consumption data into Home Assistant's **long-term statistics**, enabling native graphing without any additional cards or plugins!

#### Using Built-in Statistics Graph (Recommended)

**No installation required!** The integration automatically makes historical data available to Home Assistant's native `statistics-graph` card.

![Native Statistics Graph](https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/fuel-statistics-graph.png)

**Bar Chart - Last 7 Days:**
```yaml
type: statistics-graph
entities:
  - sensor.diesel_heater_estimated_daily_fuel_consumed
stat_types:
  - sum
period: day
days_to_show: 7
chart_type: bar
title: Daily Fuel Consumption (Last 7 Days)
```

**Line Chart - Last 30 Days:**
```yaml
type: statistics-graph
entities:
  - sensor.diesel_heater_estimated_daily_fuel_consumed
stat_types:
  - sum
period: day
days_to_show: 30
chart_type: line
title: Daily Fuel Consumption (Last 30 Days)
```

**Note**: The statistics are automatically populated from your fuel history. If you have existing history data, it will be imported on the next restart!

#### Using ApexCharts Card (Alternative)

Install [ApexCharts Card](https://github.com/RomRider/apexcharts-card) via HACS for beautiful historical graphs:

**Bar Chart - Last 7 Days:**
```yaml
type: custom:apexcharts-card
header:
  title: Daily Fuel Consumption (Last 7 Days)
  show: true
  show_states: true
graph_span: 7d
span:
  start: day
all_series_config:
  type: column
  opacity: 0.8
series:
  - entity: sensor.diesel_heater_estimated_daily_fuel_history
    data_generator: |
      return Object.entries(entity.attributes.history || {})
        .slice(0, 7)
        .reverse()
        .map(([date, liters]) => [new Date(date).getTime(), liters]);
    name: Liters
    color: '#ff6b6b'
yaxis:
  - decimals: 2
    min: 0
    apex_config:
      title:
        text: Liters (L)
```

**Line Chart - Last 30 Days:**
```yaml
type: custom:apexcharts-card
header:
  title: Daily Fuel Consumption (Last 30 Days)
  show: true
graph_span: 30d
span:
  start: day
all_series_config:
  type: line
  stroke_width: 2
  curve: smooth
series:
  - entity: sensor.diesel_heater_estimated_daily_fuel_history
    data_generator: |
      return Object.entries(entity.attributes.history || {})
        .reverse()
        .map(([date, liters]) => [new Date(date).getTime(), liters]);
    name: Daily Consumption
    color: '#4ecdc4'
yaxis:
  - decimals: 2
    min: 0
    apex_config:
      title:
        text: Liters (L)
```

**Multi-Period Comparison:**
```yaml
type: custom:apexcharts-card
header:
  title: Fuel Consumption Trends
  show: true
series:
  - entity: sensor.diesel_heater_estimated_daily_fuel_history
    attribute: last_7_days
    name: Last 7 Days
    type: column
  - entity: sensor.diesel_heater_estimated_daily_fuel_history
    attribute: last_30_days
    name: Last 30 Days
    type: column
yaxis:
  - decimals: 2
    min: 0
    apex_config:
      title:
        text: Total Liters (L)
```

#### Using Built-in Cards

**Attributes Card - View History Data:**
```yaml
type: entities
title: Fuel History
entities:
  - entity: sensor.diesel_heater_estimated_daily_fuel_history
    type: attribute
    attribute: last_7_days
    name: Last 7 Days Total
  - entity: sensor.diesel_heater_estimated_daily_fuel_history
    type: attribute
    attribute: last_30_days
    name: Last 30 Days Total
  - entity: sensor.diesel_heater_estimated_daily_fuel_history
    type: attribute
    attribute: days_tracked
    name: Days Tracked
```

**Markdown Card - Formatted History:**
```yaml
type: markdown
title: Daily Fuel History
content: |
  {% set history = state_attr('sensor.diesel_heater_estimated_daily_fuel_history', 'history') %}
  {% if history %}
  | Date | Liters |
  |------|--------|
  {% for date, liters in history.items() | list | sort(reverse=true) %}
  | {{ date }} | {{ liters }} L |
  {% endfor %}
  {% else %}
  No history data available yet.
  {% endif %}
```

## Protocol Details

This integration communicates via Bluetooth LE and supports the AirHeaterBLE, HeaterCC, Sunster, Hcalory, HeatGenie, ThermoConnect, FDIK, Belief/JP, Warm Drive, and MaXpeedingRods families. See the [protocol reference](docs/protocols/README.md) for the validated transport, frame, and command details.

### AA55/AA66 Protocol (AirHeaterBLE heaters)

- **Service UUID**: `0000ffe0-0000-1000-8000-00805f9b34fb`
- **Characteristic UUID**: `0000ffe1` (read/write/notify)
- **Variants**: AA55 (18/20-byte), AA66 (20-byte), encrypted (48-byte) and unencrypted
- **Encryption**: XOR with the 8-byte ASCII key `password`
- **Default Passkey**: `1234` (configurable)

#### AA55/AA66 Commands

| Command | Function | Argument |
|---------|----------|----------|
| 1 | Status query | 0 |
| 2 | Set running mode | 0=Off, 1=Level, 2=Temperature, 3=Ventilation when advertised by the AA66 controller |
| 3 | Turn ON/OFF | 0=OFF, 1=ON |
| 4 | Set level or temperature | 1-10 (level) or 8-36 (temp) |
| 10 | Time sync | 60 * hours + minutes |
| 14 | Set language | 0=EN, 1=CN, 2=RU, 3=Silent, 4=DE, 5=TR, 6=KO |
| 15 | Set temp unit | 0=Celsius, 1=Fahrenheit |
| 16 | Set tank volume | 0-10 (index-based) |
| 17 | Set pump type | 0-3 (16µl, 22µl, 28µl, 32µl) |
| 18 | Auto Start/Stop | 0=Off, 1=On |
| 19 | Set altitude unit | 0=Meters, 1=Feet |
| 20 | Set temp offset | -9 to +9 |

### ABBA Protocol (HeaterCC/AirHeaterCC heaters)

- **Service UUID**: `0000fff0-0000-1000-8000-00805f9b34fb`
- **Write UUID**: `0000fff2` / **Notify UUID**: `0000fff1`
- **Header**: `0xABBA` (notifications) / `0xBAAB` (commands)

#### ABBA Status Response (21 bytes)

| Byte | Field | Values |
|------|-------|--------|
| 0-3 | Header | `ABBA11CC` |
| 4 | Status | 0=Off, 1=Heating, 2=Cooldown, 4=Ventilation, 6=Standby |
| 5 | Mode | 0=Level, 1=Temperature, 0xFF=Error |
| 6 | Gear/Temp | Controller-reported level or target temperature (range is controller-specific) |
| 8 | Auto Start/Stop | 0=Off, 1=On |
| 9 | Voltage | Decimal value (V) |
| 10 | Temp Unit | 0=Celsius, 1=Fahrenheit |
| 11 | Env Temp | Raw - 30 (°C) or Raw - 22 (°F) |
| 12-13 | Case Temp | uint16 (°C) |
| 14 | Altitude Unit | 0=Meters, 1=Feet |
| 15 | High Altitude | 0=Normal, 1=High |
| 16-17 | Altitude | uint16 |
| 20 | Checksum | Validation byte |

#### ABBA Error Codes (when byte 5 = 0xFF)

| Code | Error |
|------|-------|
| 2 | E2 - Voltage fault |
| 3 | E3 - Igniter fault |
| 4 | E4 - Fuel pump fault |
| 5 | E5 - Over-temperature |
| 6 | E6 - Fan fault |
| 7 | E7 - Communication fault |
| 8 | E8 - Flameout |
| 9 | E9 - Sensor fault |
| 10 | E10 - Startup failure |
| 192 | EC0 - Carbon monoxide alarm |

### CBFF Protocol (Sunster heaters)

Ventilation is available when the controller reports a supported mainboard type.
Selecting it preserves the heater’s on/off state; fan-level changes remain in ventilation mode.
Language choices follow the Sunster controller’s reported capabilities.
See the [CBFF protocol reference](docs/protocols/CBFF.md) for the controller-specific mappings.

- **Service UUID**: `0000fff0-0000-1000-8000-00805f9b34fb`
- **Write UUID**: `0000fff2` / **Notify UUID**: `0000fff1`
- **Header**: `0xCBFF` (notifications) / `0xFEAA` (commands); `0xAA77` starts encrypted V2.1 handling
- **Encryption**: Some heaters use double-XOR encryption (key1 = "passwordA2409PW", key2 = BLE MAC)
- **Packet size**: 47 bytes

#### CBFF Response (47 bytes)

| Byte | Field | Values |
|------|-------|--------|
| 0-1 | Header | `CB FF` |
| 2 | Protocol Version | Version byte |
| 10 | Run State | 2/5/6 = active, other observed values = inactive |
| 11 | Run Mode | 1/3/4=Level, 2=Temperature |
| 12 | Run Param | Level (1-10) or temp target |
| 13 | Now Gear | Current gear in temp mode |
| 14 | Run Step | Operation step |
| 15 | Fault Display | Error code (lower 6 bits) |
| 17 | Temp Unit | Lower nibble: 0=C, 1=F |
| 18-19 | Cab Temperature | int16 LE (°C) |
| 20 | Altitude Unit | Lower nibble: 0=m, 1=ft |
| 21-22 | Altitude | uint16 LE |
| 23-24 | Voltage | uint16 LE (/10) |
| 25-26 | Case Temperature | int16 LE (/10) |
| 27-28 | CO PPM | uint16 LE (/10) |
| 30-31 | Hardware Version | uint16 LE |
| 32-33 | Software Version | uint16 LE |
| 34 | Temp Compensation | int8 offset |
| 35 | Language | 255=N/A |
| 36 | Tank Volume | 255=N/A |
| 37 | Pump Model | 20=RF off, 21=RF on, other=pump type |
| 38 | Backlight | 255=N/A |
| 39-40 | Startup/Shutdown Temp Diff | 255=N/A |
| 42 | Auto Start/Stop | 0=Off, 1=On |
| 44-45 | Remaining Run Time | uint16 LE, 65535=N/A |

## Changelog

### Unreleased
- **Translations**: Entity names, states, select options, config/options flow, services, and error messages are translated into all 65 Home Assistant languages (Polish from the community, other locales machine-translated for the first release; wording fixes welcome as issues).
- **BREAKING (state values)**: Sensor and select state values are now stable keys instead of English display text — for example running step `Standby` → `standby`, running mode `Level` → `level`, language `English` → `english`, backlight `Off` → `backlight_off`. The displayed text is translated as before, but automations, scripts, and dashboards that match the old English state or option text must be updated to the new keys. Entity unique IDs are unchanged.

### Version 2.1.5-beta.1
- **Automatic burn-off**: Run at maximum power to burn soot, then restore the previous heating mode and setpoint
  - **Tested only on AA55 Encrypted devices.** Behavior on other protocols is unverified.
  - Enable with `switch.*_automatic_burnoff` (off by default)
  - Duration via `number.*_burnoff_duration` (default 10 minutes, range 1-30)
  - In-run after `number.*_burnoff_after_hours` of RUNNING time and/or `number.*_burnoff_after_cycles` controller heat cycles (both default 0). Starts only on an established RUNNING step
  - HA Off burns only if dirty since the last successful burn-off, then restores and powers off. A clean Off powers off immediately
  - External power Off (LCD or ECU) while heating or in cooldown sets pending; the next RUNNING start burns and does not re-ignite while off. Idle ON+standby Off does not set pending
  - `button.*_power_off_now` skips burn-off and powers off immediately
  - `button.*_run_burnoff` runs max power without shutting down
  - Diagnostics: Burn-off Active, Burn-off Pending, Burn-off Remaining, Heat Cycles Since Burn-off, Heat Hours Since Burn-off
  - Off during burn-off skips remaining time, restores, and powers off. Turning the heater on cancels a delayed off and restores the previous mode
  - Disabling the switch mid-cycle restores the previous mode and keeps heating, and clears a deferred pending start
  - Starts only while actually heating. Skipped when already off, in Auto Start/Stop idle (ON + standby), in ECU cooldown, or in ventilation mode
  - If the controller or ECU stops the heater during burn-off, the cycle is cancelled and no extra off is sent. Restore waits until cooldown ends or the next HA turn-on. A near-complete abort counts as success. An early in-run abort retries once; a second abort skips further hours/cycles in-run until the next successful cycle
  - Completing the timer resets soot even if restore is still deferred, and does not send a second off if the ECU is already in cooldown
  - The saved mode and setpoint are kept if restore writes fail. An in-progress cycle survives Home Assistant restart and waits for a live ECU status before completing
  - **Limitation:** Home Assistant cannot intercept an external Off already in progress. That Off is deferred to the next heat. The LCD is not locked during burn-off

### Version 2.1.4 (Latest)
- **Hcalory Protocol Improvements** (95% completion)
  - Fixed MVP1/MVP2 command routing for all Hcalory heaters
  - Fixed Auto Start/Stop toggle (HCALORY_POWER_AUTO_TOGGLE)
  - Fixed cmd 18 routing for Hcalory-specific commands
  - Temperature 97°F fix for Fahrenheit-based heaters
  - Mode switching Level/Temperature fix
- **FEAA/Sunster Protocol** (60% completion — new protocol support)
  - Full FEAA encrypted protocol support for Sunster heaters
  - Protocol detection independent of device MAC address
  - Altitude parsing fix (divide by 10.0)
  - Ventilation mode (run_mode=3) support
  - Fixed set_mode command to use native FEAA payload
  - Removed incorrect AA55 fallback for config commands
  - Reverted ffe3/ffe4 characteristic switch (Sunster uses ffe1 for all)
- **Library**: `diesel-heater-ble` 0.3.2
  - HeaterState dataclass for structured data
  - FEAA byte value fixes and encryption improvements
  - All 169 tests passing
- Special thanks to @Xev for extensive FEAA protocol research, btsnoop analysis, and Sunster app reverse engineering
- Special thanks to @BradleyDeLar for FEAA/Sunster device testing and btsnoop captures

### Version 2.0.0
- **BREAKING: Integration renamed from `vevor_heater` to `diesel_heater`**
  - Better reflects multi-brand support (Vevor, BYD, HeaterCC, Sunster, and other Chinese diesel heaters)
  - **Automatic migration**: Storage files and entity history are preserved when upgrading
  - New domain: `diesel_heater`, new service: `diesel_heater.send_command`
  - Entity IDs will be regenerated with new domain prefix (e.g., `sensor.diesel_heater_interior_temperature`)
  - HACS users: Remove old integration, add new repository URL, install fresh
- **Repository renamed** to `homeassistant-diesel-heater`
- **PyPI Library**: Protocol code extracted to standalone `diesel-heater-ble` package on PyPI

### Version 1.0.27
- **Conditional Entity Creation**: Entities are now created only if the detected BLE protocol supports them (Issue #28)
  - AA55/AA66 basic protocols only create core entities
  - Extended entities (backlight, offset, CO) only for encrypted protocols and CBFF
  - Config entities (language, pump type, tank volume) only for AA66Encrypted and CBFF
  - Unit switches only for AA66Encrypted, ABBA, CBFF
  - Mode 0 (unknown) creates all entities as safe fallback
- **Backlight Select Entity**: Replaced 0-100 number slider with discrete value select matching the Vevor app (Issue #25)
  - Values: Off, 1-10, 20, 30, ..., 100
- **CBFF/Sunster Protocol**: Support for Sunster TB10Pro WiFi and similar heaters
  - 47-byte CBFF notifications with optional double-XOR encryption
  - Full sensor support: HW/SW version, remaining run time, temp diff, CO
- **Entity Unique ID Migration**: Seamless migration from older entity names — history is preserved
- **Standalone Protocol Library**: `diesel_heater_ble` package extracted for future PyPI/HA core submission
- **`entry.runtime_data` Pattern**: Migrated to modern HA config entry data pattern
- **Estimated Fuel Sensors**: Renamed fuel tracking sensors with "Estimated" prefix for clarity
  - Added "Estimated Fuel Since Refuel" sensor
- **ABBA Fixes**: Fixed power off (toggle via 0xA1), fixed device detection regression, fixed case_temperature byte order
- **BLE Resilience**: Status request retries (3x) and stale data tolerance (3 cycles) before going Unavailable
- **Manifest**: Added `integration_type: device` and `loggers` for HA core preparation
- **Test Suite**: 213 tests covering all 6 protocol parsers, config flow, and library parity
- Special thanks to @Xev for extensive protocol research, beta testing, and detailed feedback

### Version 1.0.26
- **ABBA Protocol Support**: Full support for HeaterCC/AirHeaterCC app heaters
  - Status parsing (Heating, Off, Cooldown, Ventilation, Standby)
  - Temperature readings (cabin and case)
  - Mode display (Level/Temperature)
  - Voltage reading and ABBA-specific error code detection (E2-E10, EC0)
- **Configuration Settings** (AirHeaterBLE-like):
  - Language selection (English, Chinese, German, Silent, Russian)
  - Temperature Unit (Celsius/Fahrenheit)
  - Altitude Unit (Meters/Feet)
  - Tank Volume selection (None, 5L-50L) via index-based dropdown
  - Pump Type selection (16µl, 22µl, 28µl, 32µl)
  - Temperature Offset (-9 to +9)
- **Auto Temperature Offset**: Automatic offset adjustment using external HA temperature sensor
  - Configure external sensor in integration options
  - Automatically calculates and sends offset to heater
  - Configurable maximum offset (1-9)
  - Persists state across restarts
- **Climate Presets**: Added Away and Comfort presets with configurable temperatures
- **Entity Organization**: Diagnostic sensors moved to diagnostic category, configuration entities to config category
- **Improved Error Handling**: Better error detection and reporting for all protocols
- **Debug Service**: `diesel_heater.send_command` for raw BLE command debugging
  - Target specific heaters by MAC address
  - Supports negative argument values (-128 to 127)
- Special thanks to @Xev and @postal for extensive testing and ABBA protocol research

### Version 1.0.25
- **Statistics Graphing Fix**: Fixed `async_add_external_statistics` for HA 2026.11+ compatibility
  - Fixed timestamp format (now uses midnight instead of end of day)
  - Added `mean_type` and `unit_class` to StatisticMetaData
  - Statistics now appear correctly in Developer Tools → Statistics
- **Preset Mode Fix**: Fixed PRESET_NONE not persisting after page refresh
  - Added `_user_cleared_preset` flag to prevent auto-detection from overriding "None" selection
  - Fixed preset_mode to return "none" string instead of Python None

### Version 1.0.22
- **Statistics Fix**: Fixed "Invalid statistic_id" error preventing statistics graphs from working
  - `statistic_id` now includes device MAC address for uniqueness
  - Supports multiple heaters without conflicts

### Version 1.0.21
- **Custom PIN Support**: Heaters with custom PINs can now be configured
  - Added PIN option in config flow during setup (default: 1234)
  - PIN can be changed later in integration options
  - Users who changed their PIN via the Vevor app can now use this integration

### Version 1.0.20
- **Auto Start/Stop Switch**: New switch entity to toggle automatic temperature control with full stop
  - When enabled in Temperature mode, the heater completely stops when room temp reaches 2°C above target
  - Without this, the heater only reduces power to level 1 but keeps running
- **Time Sync Button**: Sync heater's internal clock with Home Assistant time
- **Ventilation Mode Detection**: Now properly detects Ventilation mode (running_step=6)
- **Better Temperature Unit Detection**: Uses byte 27 to detect Celsius vs Fahrenheit instead of `>50` heuristic
- **Auto Start/Stop State Parsing**: Reads byte 31 to show current Auto Start/Stop state
- Based on protocol analysis by @Xev and the [warehog/esphome-diesel-heater-ble](https://github.com/warehog/esphome-diesel-heater-ble) project

### Version 1.0.19
- **Set Level Statistics**: Added `state_class: measurement` to enable graphing in HA statistics
- **Level Control Availability Fix**: Level control (fan entity) is now only available in Level Mode
  - In Manual mode (mode 0), level control shows as unavailable (only Start/Stop allowed)
  - In Temperature mode (mode 2), level control is unavailable (automatic)

### Version 1.0.18
- **Temperature Unit Auto-Detection Fix**: Fixed temperature setting on some mode 4 heaters
  - Auto-detect whether heater uses Celsius or Fahrenheit from its response
  - Send temperature commands in the same unit the heater expects
  - Fixes issues on Celsius-based mode 4 heaters (e.g., Vevor XMZ-F-D5)

### Version 1.0.17
- **Runtime Tracking**: Track how long your heater runs with new sensors
  - Daily Runtime - Hours of operation today (resets at midnight)
  - Total Runtime - Cumulative hours of operation
  - Daily Runtime History - Last 30 days of runtime data
  - Tracks only when heater is in "Running" step
  - Persistent storage and native HA Statistics integration for graphing

### Version 1.0.16
- **18-byte AA55 Protocol Support**: Some heaters send 18-byte AA55 packets instead of 20-byte
  - Integration now accepts both variants
  - Fixes "Unknown protocol, length: 18" warnings
  - Thanks to @zak4206 for identifying this issue

### Version 1.0.15
- **OptionsFlow Fix**: Fixed crash on Home Assistant 2024.1+
  - Fixed `AttributeError: property 'config_entry' has no setter`
  - `OptionsFlow.config_entry` is now automatically set by the framework

### Version 1.0.14
- **F-variant UUID Support**: Fixed connection for F-variant heaters (e.g., ZM8006)
  - Integration now automatically tries both UUID variants: `FFE0/FFE1` and `FFF0/FFF1`
  - Fixes "Could not find heater characteristic" error
- **Renamed to Auto Temperature Mode**: Better aligns with AirHeaterBLE app terminology

### Version 1.0.13
- **BLE Connection Resilience**: Improved stability for intermittent Bluetooth connections
  - Added "stale data tolerance" - keeps last valid sensor values for 3 failed cycles instead of immediately showing unavailable
  - Reduced log spam by using debug level for repeated connection failures
  - Only shows warning after 4+ consecutive failures
  - Better connection failure handling with cached last valid data

### Version 1.0.12
- **Case Temperature Auto-Detection**: Fixed case temperature parsing for heaters that send direct °C values
  - Some heaters (AA66 unencrypted) send case temperature as direct °C, not 0.1°C format
  - Added auto-detection: if raw value > 350, divide by 10 (0.1°C format); otherwise use raw value (direct °C)
  - Thanks to Umberto for reporting and testing

### Version 1.0.11
- **AA66 Encrypted Protocol Support**: Fixed temperature control for heaters using AA66 encrypted protocol (mode 4)
  - Added protocol-aware command building with extensive debug logging
  - Fixed: Always use AA55 commands (heater only accepts AA55, regardless of response protocol)
  - Fixed: Convert temperature to Fahrenheit for mode 4 heaters that use Fahrenheit internally
  - Fixed: Use `round()` instead of `int()` for temperature conversion to avoid off-by-one errors
- Tested and confirmed working with ESPHome BLE proxy setups
- Resolves Issue #1 for users with AA66 encrypted heaters

### Version 1.0.10
- **ESPHome BLE Proxy Fix**: Fixed temperature setting for ESPHome BLE proxy users (Issue #1)
  - Fixed temperature range from 1-36 to correct 8-36°C
  - Changed BLE write to use `response=False` to avoid 'Insufficient authorization' error with ESPHome BLE proxy and other BLE relay setups
  - Added logging for temperature setting commands
- Resolves issue where target temperature would always revert to 36°C

### Version 1.0.9
- **Critical BLE Connection Stability Fixes**: Resolved 7 major connection problems causing heater unavailability
  - Fixed notification UUID mismatch preventing proper disconnect/reconnect
  - Added proper connection cleanup on failures
  - Increased status request timeout from 2s to 5s
  - Added device wake-up mechanism for deep sleep recovery
  - Limited internal retry attempts to reduce log spam
  - Added service discovery validation
  - Improved connection state cleanup
- Eliminates 'No status received' errors, 'Failed to cancel connection' errors, and '[org.bluez.Error.InProgress]' errors

### Version 1.0.8
- **Native Statistics Graphing**: Daily fuel consumption now automatically imports into Home Assistant statistics
  - No ApexCharts or custom cards needed!
  - Use built-in `statistics-graph` card for beautiful bar/line charts
  - Historical data automatically imported at startup
  - Existing fuel history (up to 30 days) is retroactively imported
  - Works natively with Home Assistant's energy dashboard integration
- **Documentation Fix**: Corrected entity names in README
  - Updated all sensor entity IDs from `sensor.vevor_heater_*` to `sensor.vevor_diesel_heater_*`
  - Fixed dashboard card examples with correct entity names
- **Minor Fix**: Improved sensor availability when heater is offline to prevent graph spikes

### Version 1.0.7
- **New Feature**: Historical Daily Fuel Consumption Tracking
  - Added `sensor.diesel_heater_estimated_daily_fuel_history` to track daily fuel consumption over time
  - Stores last 30 days of consumption data with automatic cleanup
  - History persists across Home Assistant restarts
  - Daily values automatically saved to history at midnight before reset
  - New sensor attributes:
    - `history` - Complete daily consumption history (date -> liters)
    - `days_tracked` - Number of days in history
    - `total_in_history` - Total fuel consumed in tracked period
    - `last_7_days` - Total consumption for last 7 days
    - `last_30_days` - Total consumption for last 30 days
- **Dashboard Integration**: Added comprehensive graphing examples
  - ApexCharts configurations for bar and line charts
  - Built-in card examples (markdown, attributes)
  - Support for 7-day, 30-day, and custom time ranges
- **Data Persistence**: History automatically saved with daily resets

### Version 1.0.6
- **Critical Fixes**: Prevent crashes and fix daily fuel reset when heater is offline
  - Fixed commands (turn on/off, set level/temperature) causing HA crashes when heater disconnected
  - Commands now check connection status before requesting refresh
  - Only refresh state if command was successfully sent
  - Fixed daily fuel counter not resetting at midnight when heater offline
  - Daily reset check now runs on every coordinator update regardless of connection
  - Reset happens even if heater is off/unreachable at midnight

### Version 1.0.5
- **Critical Fix**: Prevent Home Assistant crashes during integration startup
  - Added 30-second timeout on initial connection attempt
  - Setup now completes even if heater is offline/unreachable
  - Integration retries connection in background every 30 seconds
  - Entities show as "unavailable" until connection succeeds
  - **Home Assistant now starts normally** even if heater is off/out of range
  - Improved logging with helpful troubleshooting messages

### Version 1.0.4
- **Bug Fix**: Fixed Daily Fuel Consumed sensor not resetting at midnight
  - Added runtime check for date change (previously only checked at startup)
  - Daily counter now properly resets to 0.0L when midnight passes
  - Separate tracking for daily vs total fuel consumption
  - Data automatically saved after midnight reset

### Version 1.0.3
- **Fuel Consumption Tracking** - Monitor fuel usage based on power level estimation
  - Hourly consumption rate sensor (L/h) - instantaneous rate with decimal precision
  - Daily fuel consumed sensor (L) - automatically resets at midnight
  - Total fuel consumed sensor (L) - lifetime consumption tracking
  - Data persisted across Home Assistant restarts
- **Bug Fixes**
  - Fixed climate entity showing as unavailable in newer HA versions
  - Fixed fuel sensors showing "Unknown" values
  - Fixed fuel tracking not updating due to protocol parser bug
  - Fixed hourly fuel consumption displaying integers instead of decimals
- **Improvements**
  - Removed non-functional "Manual" mode from running mode selector
  - Running mode can now be switched between "Level Mode" and "Temperature Mode"
  - Manual mode only accessible via physical heater buttons
- Consumption calculated using VEVOR specifications (0.16-0.52 L/h range)
- Compatible with all protocol variants (AA55/AA66, encrypted/unencrypted)

### Version 1.0.2 (Fork)
- Fixed HACS icon display by adding logo URL to hacs.json

### Version 1.0.1 (Fork)
- Fixed HACS 2.0+ compatibility by restructuring repository
- Moved integration files to `custom_components/vevor_heater/`
- Added `hacs.json` configuration file
- Added VEVOR brand icon for better visual identification
- Updated repository URLs and metadata
- Maintained full compatibility with original integration

### Version 1.0.0 (Original)
- Initial release by [@MSDATDE](https://github.com/MSDATDE)
- Full climate entity support with thermostat control
- Heater level control via fan entity
- Multiple running modes (Manual, Level, Temperature)
- Comprehensive sensor suite
- Bluetooth LE connectivity
- Temperature calibration feature

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Acknowledgments

- **Original Author**: [@MSDATDE](https://github.com/MSDATDE) - Thank you for creating this excellent integration!
- **Original Repository**: [MSDATDE/homeassistant-vevor-heater](https://github.com/MSDATDE/homeassistant-vevor-heater)
- **@Xev** - Extensive testing, protocol research, ABBA/CBFF/FEAA protocol analysis, Sunster app reverse engineering, btsnoop packet analysis, and invaluable feedback throughout development
- **@BradleyDeLar** - FEAA/Sunster device testing, btsnoop captures, and detailed bug reports
- **@postal** - ABBA protocol byte mapping and verification
- **@triptyx-ux** - ABBA and CBFF/Sunster heater testing
- **@zak4206** - 18-byte AA55 protocol identification
- **@warehog** - [esphome-diesel-heater-ble](https://github.com/warehog/esphome-diesel-heater-ble) protocol documentation and AirHeaterBLE app analysis
- Based on the [vevor-ble-bridge](https://github.com/andyrak/vevor-ble-bridge) protocol documentation
- Thanks to the Home Assistant community for support and testing

## Support

If you encounter issues, please:
1. Check the [Issues](https://github.com/Spettacolo83/homeassistant-diesel-heater/issues) page
2. Enable debug logging and include logs in your report:
   ```yaml
   logger:
     logs:
       custom_components.diesel_heater: debug
       diesel_heater_ble: debug
   ```
3. Provide your heater model, protocol type (AA55/AA66/ABBA), and which app works with your heater (AirHeaterBLE or AirHeaterCC)

---

**Disclaimer**: This is an unofficial integration and is not affiliated with Vevor or BYD.
