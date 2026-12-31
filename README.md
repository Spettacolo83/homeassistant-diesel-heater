<p align="center">
  <img src="https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/logo@2x.png" alt="Diesel Heater" height="120"/>
</p>

<h1 align="center">Diesel Heater - Home Assistant Integration</h1>

<p align="center">
  <a href="https://github.com/Spettacolo83/homeassistant-diesel-heater#install-diesel-heater"><img src="https://img.shields.io/badge/Marketplace-Default-41BDF5.svg" alt="Marketplace Default"></a>
  <a href="https://github.com/Spettacolo83/homeassistant-diesel-heater/releases"><img src="https://img.shields.io/github/release/Spettacolo83/homeassistant-diesel-heater.svg" alt="GitHub release"></a>
  <a href="https://github.com/Spettacolo83/homeassistant-diesel-heater/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Spettacolo83/homeassistant-diesel-heater.svg" alt="License"></a>
</p>

Control diesel air and water heaters from Home Assistant over **Bluetooth**—local control, no vendor cloud. The integration speaks the same protocols as common phone apps (AirHeaterBLE, HeaterCC, Sunster, Hcalory, Warm Drive, and others). See [supported devices](docs/SUPPORTED-DEVICES.md) for brands, apps, and Bluetooth families.

Maintained fork of [@MSDATDE](https://github.com/MSDATDE)'s [homeassistant-vevor-heater](https://github.com/MSDATDE/homeassistant-vevor-heater), extended for multiple controller types and marketplace distribution.

## Install Diesel Heater

**Diesel Heater** is on the default **Community Store marketplace** list. You do not need a custom repository for a normal install.

[![Open your Home Assistant instance and open Diesel Heater in the Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Spettacolo83&repository=homeassistant-diesel-heater&category=integration)
[![Open your Home Assistant instance and start setting up Diesel Heater.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=diesel_heater)

1. Click **Open in Marketplace** (or **Community Store** → **Integrations**), search **Diesel Heater**, and download. Restart if prompted.
2. Click **Add Diesel Heater** (or **Settings** → **Devices & services** → **Add integration**).
3. **Close the heater mobile app** before pairing, then follow the prompts (PIN or connection password depends on your controller).

[Manual install, pre-releases, or forks](docs/INSTALL.md)

## Features

- **Climate control** — target temperature, level, and modes your controller exposes
- **Live sensors** — voltage, temperatures, state, and protocol-specific telemetry
- **Bluetooth LE** — direct connection from Home Assistant or an ESPHome Bluetooth proxy
- **Fuel estimates** — optional local consumption estimates for established air-heater protocols ([how it works](docs/protocols/FUEL.md))
- **Smart entities** — timers, unit switches, tank/pump settings, and burn-off only appear when your protocol supports them
- **Persistence** — fuel totals and integration state survive restarts

After setup, use **Configure** on the integration for Bluetooth source, connection policy, fuel calibration, and other options. Entity lists vary by protocol: [configuration guide](docs/CONFIGURATION.md).

## Before you connect

Most pairing failures come from the phone app still holding the connection:

1. **Quit the vendor app** (force-close on mobile) and wait until the heater advertises again.
2. **ESPHome proxy limits** — proxies often allow only a few simultaneous BLE links; a dedicated proxy near the heater helps.
3. **Raspberry Pi Bluetooth** — an external USB adapter or proxy is often more reliable than built-in Pi BLE.
4. **Distance** — move the adapter or proxy closer; metal and water block BLE.

Full walkthrough: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)

## Screenshots

Screenshots below are being refreshed for current integration builds (English UI, **Estimated … Fuel** sensor names). How to recapture: [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md).

**Fuel and status** (local estimates, not pump measurements; entities vary by protocol):

![Fuel consumption sensors](https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/fuel-consumption-sensors.png)

**Heater controls** (climate, power, level, and mode-related entities):

![Heater controls](https://raw.githubusercontent.com/Spettacolo83/homeassistant-diesel-heater/main/docs/images/heater-controls.png)

Example dashboard YAML: [docs/DASHBOARDS.md](docs/DASHBOARDS.md)

## Supported controllers (overview)

The same physical heater brand may use different Bluetooth stacks. The integration detects the **protocol family**, not just the logo on the box. Common app ↔ protocol pairs include:

| Phone app (examples) | Typical use |
| --- | --- |
| AirHeaterBLE / Booyood | Vevor, BYD, many FFE0 air heaters |
| AirHeaterCC | HeaterCC / ABBA controllers |
| Sunster | CBFF / FEAA (e.g. TB10Pro) |
| Hcalory | MVP1 / MVP2 (e.g. HBU1S) |
| Warm Drive | `Air Heater` identity (Warm Drive / some MUDIRO) |
| Heat Genie | HeatGenie / Boygu |
| ThermoConnect | Webasto Cronus Smart |

Full matrix, service UUIDs, and tested models: [docs/SUPPORTED-DEVICES.md](docs/SUPPORTED-DEVICES.md). Wire formats: [docs/protocols/README.md](docs/protocols/README.md).

## Documentation

| Guide | Link |
| --- | --- |
| User guide index | [docs/README.md](docs/README.md) |
| Install (manual & pre-release) | [docs/INSTALL.md](docs/INSTALL.md) |
| Troubleshooting | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) |
| Configuration & entities | [docs/CONFIGURATION.md](docs/CONFIGURATION.md) |
| Dashboards & fuel graphs | [docs/DASHBOARDS.md](docs/DASHBOARDS.md) |
| Find Bluetooth MAC | [docs/FINDING-MAC.md](docs/FINDING-MAC.md) |
| Release history | [CHANGELOG.md](CHANGELOG.md) |
| Contributing | [CONTRIBUTING.md](CONTRIBUTING.md) |

## Contributing

Contributions are welcome—please open a pull request. Development setup and expectations: [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT — see [LICENSE](LICENSE).

## Support

- [GitHub Issues](https://github.com/Spettacolo83/homeassistant-diesel-heater/issues) for bugs and feature requests
- When reporting, include heater model, which mobile app works with it, and debug logs:

```yaml
logger:
  logs:
    custom_components.diesel_heater: debug
    diesel_heater_ble: debug
```

## Acknowledgments

Thanks to [@MSDATDE](https://github.com/MSDATDE) and the original Vevor integration contributors, [@Xev](https://github.com/Xev), [@BradleyDeLar](https://github.com/BradleyDeLar), and everyone who tested and reverse-engineered controller protocols. See git history and [CHANGELOG.md](CHANGELOG.md) for detailed credits by release.

---

**Disclaimer:** Unofficial integration; not affiliated with Vevor, BYD, or other heater manufacturers.