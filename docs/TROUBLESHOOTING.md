# Troubleshooting

[← Back to README](../README.md)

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
