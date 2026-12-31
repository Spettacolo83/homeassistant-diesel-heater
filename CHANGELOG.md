# Changelog

### Unreleased
- **Translations** (opens with [PR #235](https://github.com/Spettacolo83/homeassistant-diesel-heater/pull/235)): Entity names, states, select options, config and options flows, services, and error messages in all 65 Home Assistant UI languages (Polish from the community; other locales machine-translated for the first release — wording fixes welcome as issues).
- **BREAKING (state values)**: Sensor and select **state** values use stable keys instead of English display text (for example running step `Standby` → `standby`, running mode `Level` → `level`, language `English` → `english`, backlight `Off` → `backlight_off`). Display text is translated as before, but automations, scripts, and dashboards that matched the old English state or option text must use the new keys. Entity unique IDs are unchanged.

### Version 2.1.5.5 (Latest)
Stable release combining the former #202, #224, #227, #230, and #232 bundle, plus ABBA high-altitude toggle follow-up. Pins `diesel-heater-ble>=0.3.17`.
- **Connection policy**: Optional Release between polls per heater (Persistent Bluetooth remains the default).
- **Bluetooth source**: Per-heater Auto, one BLE adapter, or one ESPHome proxy.
- **AA55 / AA66 Encrypted**: Confirm mode, power, setpoint, timer, offset, backlight, tank, pump, and auto settings from reported status; dedicated backlight encoding; ventilation when the board supports it; closes #228 (sync time acknowledged but panel clock unchanged).
- **ABBA / HeaterCC**: Skip high-altitude toggle when already matched; preserve reported zero level for relative level math.
- **HeatGenie, Hcalory, Belief/JP, FDIK, Neo**: HeatGenie fan-only and five-speed control; Hcalory password handshake before control; Belief identity retries; FDIK requires solicited feedback for mode changes; Neo connection-code validation and password repair paths.
- **Lifecycle**: Reconnect backoff no longer consumed by the connect deadline; shutdown finishes if fuel save fails; failed power writes surface to climate/switch actions.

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

### Version 2.1.4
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
