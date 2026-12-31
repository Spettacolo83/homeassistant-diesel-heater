# Installation

## Community Store marketplace (recommended)

**Diesel Heater** is on the default marketplace list. You do not add a custom repository for normal installs.

Use the **Open in Marketplace** and **Add Diesel Heater** buttons on the [project README](../README.md#install-diesel-heater), or follow these steps:

1. **Community Store** → **Integrations** → search **Diesel Heater** → download. Restart if prompted.
2. **Settings** → **Devices & services** → **Add integration** → **Diesel Heater**.
3. Close the heater’s mobile app before pairing over Bluetooth.

### My Home Assistant links

```markdown
[![Open your Home Assistant instance and open Diesel Heater in the Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Spettacolo83&repository=homeassistant-diesel-heater&category=integration)

[![Open your Home Assistant instance and start setting up Diesel Heater.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=diesel_heater)
```

## Pre-releases or GitHub forks

**Integrations** → menu (⋮) → **Custom repositories** → add `https://github.com/Spettacolo83/homeassistant-diesel-heater`, category **Integration**, then install from **Integrations**.

## Manual install

1. Download the [latest release](https://github.com/Spettacolo83/homeassistant-diesel-heater/releases).
2. Copy `custom_components/diesel_heater` into your Home Assistant `custom_components/` folder.
3. Restart Home Assistant and add the integration under **Settings** → **Devices & services**.

## After install

- [Supported devices](SUPPORTED-DEVICES.md)
- [Protocol reference](protocols/README.md)
- [Troubleshooting](../README.md#troubleshooting)
