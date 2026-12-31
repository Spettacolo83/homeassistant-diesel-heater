# README screenshots

## Requirements (do not skip)

1. **Language:** Home Assistant frontend must be **Italian** (states such as *Connesso*, *In esecuzione*, *Caldo* on the climate card). Entity friendly names from the integration may stay English.
2. **Size:** Export PNGs at the **same pixel dimensions** as the files already in `docs/images/`. Do not change width, height, or crop style—the README layout assumes these sizes.

| File | Width × height (px) |
| --- | --- |
| `heater-controls.png` | **818 × 1588** |
| `fuel-consumption-sensors.png` | **826 × 1524** |

3. **Theme:** Dark (match current README shots).
4. **Cards:** Prefer built-in `entities` and `thermostat` cards so the shots look like what readers can build without custom cards.

## Capture dashboard (Jean HA)

| View | Path |
| --- | --- |
| Controls | `/diesel-heater-readme-docs/controls` |
| Fuel & status | `/diesel-heater-readme-docs/fuel` |

Hidden from the sidebar; admins only.

### Manual capture

- Set profile or system language to **Italiano**.
- Open the view at phone-like width (~818 px), full-page scroll if needed.
- Export/crop to the exact sizes in the table above.

### Automated capture (optional)

With **Puppet** or **WPE Screenshot Engine** installed for HA MCP:

- `language`: **`it`**
- `dark_mode`: **`true`**
- `width` / `height`: match the table (`full_page`: `true` with height `auto`, then resize only if the export differs—final file must match the table).

## After replacing PNGs

1. Commit on `docs/readme-marketplace`.
2. Confirm README **Screenshots** still uses the same filenames (no dimension change in markdown).