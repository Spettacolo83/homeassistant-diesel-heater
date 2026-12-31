# Supported devices and protocols

Heater brands share Bluetooth families (Vevor, BYD, HeaterCC, Sunster, Hcalory, HeatGenie, Warm Drive, Webasto Cronus, FDIK, Belief/JP, MaXpeedingRods, and others). Discovery uses service UUIDs plus validated status frames—not the UUID alone.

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

See the [protocol reference](protocols/README.md) for wire-level detail.
