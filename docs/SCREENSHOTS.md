# README screenshots

The PNGs in `docs/images/` were last updated in **November 2025**. They show an **Italian** Home Assistant UI and older fuel sensor names (`Daily Fuel Consumed`, etc.). Current releases use **English-friendly** labels and **`Estimated … Fuel`** sensor names where fuel tracking applies.

## Capture dashboard (Jean HA)

A private dashboard is set up for fresh shots:

| View | Path |
| --- | --- |
| Controls (entities + thermostat) | `/diesel-heater-readme-docs/controls` |
| Fuel & status (estimated fuel + telemetry) | `/diesel-heater-readme-docs/fuel` |

- **Sidebar:** hidden (`show_in_sidebar: false`)
- **Access:** admins only
- **Cards:** built-in `entities` + `thermostat` only (no custom cards), so shots match what most users can build

Open on your instance (example):  
`https://<your-ha>/diesel-heater-readme-docs/controls`

### Suggested capture settings

- **Layout:** phone-width portrait (similar to the current README images)
- **Theme:** dark (matches existing README shots)
- **Language:** English
- **State:** heater connected if possible; standby is fine for fuel rows

### Files to replace

| File | View |
| --- | --- |
| `docs/images/heater-controls.png` | `controls` (full scroll if entities + thermostat do not fit one screen) |
| `docs/images/fuel-consumption-sensors.png` | `fuel` |

Optional: `fuel-statistics-graph.png` if we add a history/statistics card later.

### Automated capture (optional)

Home Assistant MCP can render dashboards when **Puppet** or **WPE Screenshot Engine** is installed and configured with a long-lived token. Until then, export PNGs from the app or browser and drop them in `docs/images/`.

## After new images land

1. Commit PNGs on `docs/readme-marketplace`
2. Skim README **Screenshots** captions still match entity naming
3. Mark PR #233 ready for review
EOF
