# Dashboard cards and fuel graphs

[← Back to README](../README.md)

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
