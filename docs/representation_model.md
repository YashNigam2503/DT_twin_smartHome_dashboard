# Smart Home Representation Model

The Digital Twin maintains an in-memory representation model composed of a graph of entities with per-entity finite state machines, driven by configurable rules and machine learning predictions.

## 1. Entities

### `House`
Top-level entity representing the overall home and aggregated energy profile.
- **Attributes:**
  - `energy_state`: Current energy consumption mode (`night`, `active`, `quiet`).
  - `appliances_power_wh`: Latest 10-minute electric power of plug-in and kitchen appliances (Wh).
  - `lights_power_wh`: Latest 10-minute electric lighting energy (Wh).
  - `forecast_next_hour_wh`: Predicted mean appliance energy for the upcoming 60 minutes.
  - `active_alerts`: List of active alerts (e.g., `high_usage`).
  - `ml_meta`: Machine learning tracking metadata (version, validation MAE, rolling MAE, drift state, last retrain).

### `Room` (8 monitored rooms)
Represents each monitored room in the house:
1. `kitchen` (Ground Floor, wet room)
2. `living_room` (Ground Floor, open plan)
3. `laundry` (Ground Floor, wet room)
4. `office` (Ground Floor, separate block)
5. `bathroom` (Upper Floor, wet room)
6. `ironing_room` (Upper Floor)
7. `teen_room` (Upper Floor)
8. `parents_room` (Upper Floor)

- **Attributes per room:**
  - `floor`: `ground` or `upper`.
  - `is_wet_room`: `True` for bathroom, kitchen, laundry; `False` otherwise.
  - `temperature`: Current room temperature (°C).
  - `humidity`: Current room relative humidity (%).
  - `comfort_state`: Derived thermal comfort (`cold`, `comfortable`, `warm`).
  - `humidity_state`: Derived humidity condition (`dry`, `normal`, `humid`).
  - `ventilate_advice`: Actionable ventilation recommendation (`on` / `off`).
  - `mould_risk`: Mould risk warning flag (`on` / `off`).
  - `active_events`: List of active events occurring in the room (e.g., `shower`, `cooking`).

### `Outside`
Conditions directly outside the building north wall.
- **Attributes:**
  - `temperature`: North-wall temperature (`T6`, °C).
  - `humidity`: North-wall humidity (`RH_6`, %).
  - `humidity_suspect`: Flag indicating whether the outdoor humidity sensor is pinned at extreme limits (<= 1% or >= 99.9%).

### `Weather`
Hourly regional observations from the nearby Chièvres Airport station (~12 km away).
- **Attributes:**
  - `temperature`: Outdoor temperature (`T_out`, °C).
  - `pressure`: Atmospheric pressure (`Press_mm_hg`, mmHg).
  - `humidity`: Outdoor relative humidity (`RH_out`, %).
  - `windspeed`: Wind speed (`Windspeed`, m/s).
  - `visibility`: Visibility distance (`Visibility`, km).
  - `dewpoint`: Dew point temperature (`Tdewpoint`, °C).
  - `last_ts`: Timestamp of last hourly observation.

### `Sensor` (26 streams)
Metadata and operational health for each stream:
- **Attributes:**
  - `id`: Sensor identifier (`<location>/<quantity>`).
  - `quantity`: Physical quantity measured.
  - `unit`: Measurement unit.
  - `cadence_minutes`: Polling interval (10 min for indoor/energy, 60 min for weather).
  - `last_value`: Most recent value received.
  - `last_ts`: Timestamp of the reading.
  - `health`: Operational status (`ok`, `stale`, `suspect`).

---

## 2. Sensor-to-Entity Mapping

| Sensor ID | Monitored Entity | Quantity | Cadence |
|---|---|---|---|
| `energy/appliances` | `House` | `appliances` | 10 min |
| `energy/lights` | `House` | `lights` | 10 min |
| `kitchen/temperature`, `kitchen/humidity` | `Room` (`kitchen`) | `temperature`, `humidity` | 10 min |
| `living_room/temperature`, `living_room/humidity` | `Room` (`living_room`) | `temperature`, `humidity` | 10 min |
| `laundry/temperature`, `laundry/humidity` | `Room` (`laundry`) | `temperature`, `humidity` | 10 min |
| `office/temperature`, `office/humidity` | `Room` (`office`) | `temperature`, `humidity` | 10 min |
| `bathroom/temperature`, `bathroom/humidity` | `Room` (`bathroom`) | `temperature`, `humidity` | 10 min |
| `ironing_room/temperature`, `ironing_room/humidity` | `Room` (`ironing_room`) | `temperature`, `humidity` | 10 min |
| `teen_room/temperature`, `teen_room/humidity` | `Room` (`teen_room`) | `temperature`, `humidity` | 10 min |
| `parents_room/temperature`, `parents_room/humidity` | `Room` (`parents_room`) | `temperature`, `humidity` | 10 min |
| `outside_north/temperature`, `outside_north/humidity` | `Outside` | `temperature`, `humidity` | 10 min |
| `weather/temperature`, `weather/pressure`, `weather/humidity`, `weather/windspeed`, `weather/visibility`, `weather/dewpoint` | `Weather` | `temperature`, `pressure`, `humidity`, `windspeed`, `visibility`, `dewpoint` | 60 min |

---

## 3. Spatial and Structural Relations

Configured in `twin/app/model/layout.yaml` (derived from Candanedo et al., 2017):

1. **`part_of`**:
   - All rooms `part_of` `House`.
2. **`open_to`** (shared air circulation, no wall):
   - `kitchen` <-> `living_room` (open plan space across the dining table).
3. **`shares_wall`** (physical boundary wall):
   - `laundry` <-> `kitchen`
   - `parents_room` <-> `ironing_room`
   - `ironing_room` <-> `teen_room`
4. **`connected_via_unmonitored`**:
   - `office` connects to the house through the entrance hall.
   - `bathroom` connects to the bedrooms through the upper landing.
5. **`exposed_to Outside`**:
   - Outside sensor node 6 mounted outside the north wall above the garage roof.

---

## 4. Derived States and FSM Transitions

All thresholds and hysteresis bands are defined in `twin/app/rules/thresholds.yaml`.

### A. Room Comfort State (`cold`, `comfortable`, `warm`)
- Base thresholds: Cold < 18.0 °C, Comfortable 18.0 to 24.0 °C, Warm > 24.0 °C.
- Hysteresis band: ±0.5 °C (sensor accuracy of DHT-22).
  - `cold` -> `comfortable` when temp >= 18.5 °C.
  - `comfortable` -> `cold` when temp < 17.5 °C.
  - `comfortable` -> `warm` when temp > 24.5 °C.
  - `warm` -> `comfortable` when temp <= 23.5 °C.

### B. Room Humidity State (`dry`, `normal`, `humid`)
- Base thresholds: Dry < 30.0 %, Normal 30.0 to 70.0 %, Humid > 70.0 %.
- Hysteresis band: ±3.0 % (sensor accuracy of DHT-22).
  - `dry` -> `normal` when RH >= 33.0 %.
  - `normal` -> `dry` when RH < 27.0 %.
  - `normal` -> `humid` when RH > 73.0 %.
  - `humid` -> `normal` when RH <= 67.0 %.

### C. Ventilate Advice (`on` / `off`)
- Trigger: Relative humidity above 70% continuously for 60 minutes (6 consecutive 10-minute intervals).

### D. Mould Risk (`on` / `off`)
- Trigger: Share of time spent with humidity above 70% over the last 24 hours exceeds 10% (> 14 readings).
- **Shower Mute Window:** Time spent during an active shower event and for 60 minutes after it ends is excluded from the mould risk calculation, preventing spurious mould alerts from routine bathing.

### E. House Energy State (`night`, `active`, `quiet`)
- `night`: Twin time between 23:00 and 06:00 and appliance energy <= night baseline.
- `active`: Appliance energy > 75th percentile for that hour of day in the training distribution.
- `quiet`: All other operating conditions.

### F. Sensor Health (`ok`, `stale`, `suspect`)
- `stale`: No reading received for more than 2x the sensor's cadence in twin time.
- `suspect`: Reading pinned at known sensor limits (e.g. `outside_north/humidity` <= 1.0% or >= 99.9%).
- Health is checked when a reading arrives and again for every sensor at the end of each tick, against that tick's timestamp and the sensor's own cadence (10 min for room and energy sensors, 60 min for weather). A sensor that has stopped sending therefore turns `stale`, and it returns to `ok` with its next reading. Sensors that have never sent a reading are not marked stale, and the end-of-tick check never clears `suspect`.
- The dashboard header shows this as a sensor health pill ("SENSORS OK" or "N SENSOR ISSUES"), with a line underneath listing each affected sensor and its state.

---

## 5. Event Detectors

1. **`shower`** (Room: `bathroom`):
   - **Start:** Humidity increases by >= 8.0 percentage points within 20 minutes.
   - **Pre-event level:** Minimum humidity in the 20-minute window prior to the spike.
   - **End:** Humidity returns to within 5.0 points of pre-event level, or after 120 minutes.
2. **`cooking`** (Room: `kitchen`):
   - **Start:** Humidity increases by >= 5.0 percentage points within 20 minutes.
   - **Pre-event level:** Minimum humidity in the 20-minute window prior to the spike.
   - **End:** Humidity returns to within 5.0 points of pre-event level, or after 120 minutes.
3. **`high_usage`** (Entity: `House`):
   - **Trigger:** Realized 1-hour energy consumption exceeds the ML prediction by more than the 95th percentile residual of the validation set.
   - **Cooldown:** Minimum gap of 60 minutes between consecutive high usage alerts.

