<p align="center">
  <img src="https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/logo@2x.png" alt="Diesel Heater" height="120"/>
</p>

<h1 align="center">Diesel Heater - Home Assistant Integration</h1>

<p align="center">
  <a href="https://github.com/Spettacolo83/homeassistant-diesel-heater#install-diesel-heater"><img src="https://img.shields.io/badge/Marketplace-Default-41BDF5.svg" alt="Marketplace Default"></a>
  <a href="https://github.com/Spettacolo83/homeassistant-diesel-heater/releases"><img src="https://img.shields.io/github/release/Spettacolo83/homeassistant-diesel-heater.svg" alt="GitHub release"></a>
  <a href="https://github.com/Spettacolo83/homeassistant-diesel-heater/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Spettacolo83/homeassistant-diesel-heater.svg" alt="License"></a>
</p>


Control diesel air and water heaters from Home Assistant over **Bluetooth** (local, no cloud). Works with many brands when the controller matches a [supported protocol family](docs/SUPPORTED-DEVICES.md).

## Install Diesel Heater

On the default **Community Store marketplace** list — no custom repository for a normal install.

[![Open your Home Assistant instance and open Diesel Heater in the Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Spettacolo83&repository=homeassistant-diesel-heater&category=integration)
[![Open your Home Assistant instance and start setting up Diesel Heater.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=diesel_heater)

1. **Open in Marketplace** → search **Diesel Heater** → download. Restart if prompted.
2. **Add Diesel Heater** and complete setup.
3. **Close the heater phone app** before pairing.

[Manual install, pre-releases, forks →](docs/INSTALL.md) · [Connection problems →](docs/TROUBLESHOOTING.md)

## What you get

- Thermostat-style control (temperature, level, modes) when your heater supports them
- Live status sensors from the heater protocol
- Optional fuel-use **estimates** for common air-heater families ([details](docs/protocols/FUEL.md))

## Screenshots

![Fuel consumption sensors](https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/fuel-consumption-sensors.png)

![Heater controls](https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/heater-controls.png)

How fuel estimates work: [docs/protocols/FUEL.md](docs/protocols/FUEL.md). Dashboard YAML: [docs/DASHBOARDS.md](docs/DASHBOARDS.md).


## Documentation

| Guide | Link |
| --- | --- |
| [User guide index](docs/README.md) | All setup and usage docs |
| **Install** | [docs/INSTALL.md](docs/INSTALL.md) |
| **Troubleshooting** | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) |
| **Configuration & entities** | [docs/CONFIGURATION.md](docs/CONFIGURATION.md) |
| **Dashboards & graphs** | [docs/DASHBOARDS.md](docs/DASHBOARDS.md) |
| **Find MAC address** | [docs/FINDING-MAC.md](docs/FINDING-MAC.md) |
| **Supported devices** | [docs/SUPPORTED-DEVICES.md](docs/SUPPORTED-DEVICES.md) |
| **Protocol reference (technical)** | [docs/protocols/README.md](docs/protocols/README.md) |
| **Release history** | [CHANGELOG.md](CHANGELOG.md) |
| **Developers** | [CONTRIBUTING.md](CONTRIBUTING.md) |

Contributions are welcome! Please feel free to submit a Pull Request.

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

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
