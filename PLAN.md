# Smart Home Digital Twin: Build Plan

Plan for a coding agent. Build the system phase by phase, in order. Each phase ends with acceptance checks. Do not start a phase until the previous one passes.

## 1. What we are building

A digital shadow (one-way: house to twin, no control back) of a real house, built for the UvA Digital Twin Engineering group project.

- **Users:** the people living in the house.
- **Purpose:** show at a glance how comfortable and healthy each room is, what is happening in the house, and whether energy use is normal.
- **Data:** UCI "Appliances Energy Prediction" dataset, replayed as if live.

Course requirements that are graded and must not be broken:

1. Every sensor has its own stream and its own broker topic. One message per reading. No aggregation in the replay.
2. A reading with timestamp `T` is published at wall-clock `t0 + (T - T0) / speed`. Speed is configurable.
3. Replay and consumers are fully decoupled through a message broker.
4. The twin keeps a representation model with derived states, relations, events and transitions, not just raw values.
5. You can choose a replay time period, the twin defines an initial state for it, and then keeps state in sync with the newest readings.
6. ML is trained only on data from before the replayed period. Retraining during replay may only use data already replayed.
7. ML results are written into the representation model and updated live.
8. The visualisation updates live during replay and serves the users and purpose.
9. Everything starts with `docker compose up`.

## 2. Dataset facts (verified)

Source: https://archive.ics.uci.edu/dataset/374/appliances+energy+prediction
Mirror with the same CSV: https://github.com/LuisM78/Appliances-energy-prediction-data (`energydata_complete.csv`)

- 19,735 rows, one every 10 minutes, no gaps, no nulls.
- Range: 2016-01-11 17:00 to 2016-05-27 18:00. Timestamps are local time with no zone. Treat them as naive and never convert.
- 11,562 rows before 2016-04-01, 8,173 rows from then on.
- Drop columns `rv1` and `rv2` (random noise variables).

26 sensor streams:

| Column | Sensor id | Location | Unit | Cadence |
|---|---|---|---|---|
| Appliances | `energy/appliances` | whole house | Wh per 10 min | 10 min |
| lights | `energy/lights` | whole house | Wh per 10 min | 10 min |
| T1, RH_1 | `kitchen/temperature`, `kitchen/humidity` | kitchen | °C, % | 10 min |
| T2, RH_2 | `living_room/...` | living room | °C, % | 10 min |
| T3, RH_3 | `laundry/...` | laundry room | °C, % | 10 min |
| T4, RH_4 | `office/...` | office | °C, % | 10 min |
| T5, RH_5 | `bathroom/...` | bathroom | °C, % | 10 min |
| T6, RH_6 | `outside_north/...` | outside, north wall | °C, % | 10 min |
| T7, RH_7 | `ironing_room/...` | ironing room | °C, % | 10 min |
| T8, RH_8 | `teen_room/...` | teenager room | °C, % | 10 min |
| T9, RH_9 | `parents_room/...` | parents room | °C, % | 10 min |
| T_out, Press_mm_hg, RH_out, Windspeed, Visibility, Tdewpoint | `weather/temperature`, `weather/pressure`, `weather/humidity`, `weather/windspeed`, `weather/visibility`, `weather/dewpoint` | Chièvres airport station | °C, mmHg, %, m/s, km, °C | 60 min |

All streams are periodic. None are event-based. Document this per sensor in `docs/sensors.md`.

**Weather decision:** the weather columns are hourly station readings that the dataset authors linearly interpolated to 10 minutes. Publish weather streams only for rows where minute == 0, so only measured values are streamed. The other 20 streams publish every 10 minutes.

House and sensor facts from the dataset paper (Candanedo, Feldheim, Deramaix, "Data driven prediction models of energy use of appliances in a low-energy house", Energy and Buildings 140, 2017, pages 81 to 97):

- Passive house in Stambruges, Belgium, finished December 2015. 280 m² floor area, 220 m² heated. Four occupants: two adults and two teenagers. One adult regularly works in the home office.
- A wood stove provides most of the heating. Ventilation is a heat recovery unit. Neither is in the dataset.
- Room sensors are battery ZigBee nodes with DHT-22 sensors, accuracy ±0.5 °C and ±3% relative humidity, sending about every 3.3 minutes. The dataset holds 10-minute averages.
- Energy comes from M-Bus meters read every 10 minutes. `Appliances` is one sub-meter covering plug-in and kitchen devices (fridge, cooktop, oven, dishwasher, washing machine, dryer, TVs, computers and so on). Ventilation, hot water heat pump and baseboard heaters are metered separately and are not in the dataset.
- The authors include `lights` because lighting combined with humidity is a known indicator of occupancy.
- The weather station is about 12 km from the house.
- Ground floor (paper Fig. 5): living room (node 2), laundry (node 3, next to the garage), kitchen (node 1), office (node 4). Kitchen, dining and living are open plan. The dining area has no sensor.
- Upper floor (paper Fig. 6): parents room (node 9), ironing room (node 7), teenager room 2 (node 8), bathroom (node 5). Node 6 is mounted outside on the north side at this level.
- Rooms with no sensor: dining area, garage, room 1, room 3, game room, second bathroom, attic.
- The paper's own models estimate energy at the same moment using a random 75/25 split (random forest test R² 0.54, MAE 32 Wh). That is a different and easier task than forecasting ahead with a time-ordered split, so its scores are not a target for this project.

Numbers measured on the data, used to set the rules below:

- Bathroom humidity (RH_5) stays above 70% for a full hour on 72 of about 137 days. It never stays above 70% for 6 hours. So "70% for 1 hour = mould risk" would fire every second day.
- Bathroom humidity jumps of more than 8 points within 20 minutes happen about once a day, mostly between 19:00 and 21:00.
- Appliances energy is spiky: median 60, 90th percentile 196, 99th percentile 577, max 1080 Wh.
- Quick baseline for the forecast (train before April, test April to May, target = mean of next hour): random forest MAE about 36 Wh, R² about 0.42. A "same as last hour" baseline also gets MAE about 36. Weekly error stays flat around 37 Wh over April and May.

## 3. Decisions and defaults

These are defaults chosen where the team has not decided. Keep each one in config so it can be changed without code edits.

| Topic | Default |
|---|---|
| Language | Python 3.12 |
| Broker | Eclipse Mosquitto (MQTT), QoS 1 |
| Twin service | FastAPI, paho-mqtt, pydantic, scikit-learn, SQLite for history |
| Dashboard | Static HTML + vanilla JS + SVG floor plan, live over WebSocket, charts with uPlot or Chart.js |
| Train period | all rows before `REPLAY_START` |
| Replay period | 2016-04-01 00:00 to 2016-05-27 18:00 |
| Default speed | 600 (10 minutes of data per second). 3600 for fast demos |
| Forecast | mean appliance energy over the next 60 minutes |
| House states | active, quiet, night |

## 4. Architecture

```
CSV ──> replay ──MQTT──> mosquitto ──MQTT──> twin ──WebSocket/REST──> dashboard
                                              │
                                              ├─ representation model (in memory)
                                              ├─ ML: forecast, alerts, drift monitor
                                              └─ SQLite history of received readings
```

Four containers: `mosquitto`, `replay`, `twin`, `dashboard`.

Rules:

- Only `replay` reads the CSV during the live path.
- `twin` learns about the present only through MQTT. It may read CSV rows dated before `REPLAY_START` for two things: initial training and building the initial state. Treat that as the historical archive.
- Retraining uses only readings the twin received over MQTT and stored itself.
- `twin` never uses its own wall clock for logic. Twin time is the timestamp of the latest reading.

Repo layout:

```
docker-compose.yml
.env.example
data/energydata_complete.csv
mosquitto/mosquitto.conf
replay/        Dockerfile, replay.py, sensors.yaml
twin/          Dockerfile, app/{main.py, mqtt_client.py, model/, rules/, ml/, store.py, api.py}, tests/
dashboard/     Dockerfile, index.html, app.js, floorplan.svg, style.css
docs/          sensors.md, representation_model.md
README.md
```

### MQTT contract

Sensor topic: `home/sensors/<location>/<quantity>`, for example `home/sensors/bathroom/humidity`.

Payload (JSON, one message per reading):

```json
{"sensor_id": "bathroom/humidity", "ts": "2016-04-01T07:10:00", "value": 85.2, "unit": "%"}
```

Control topic `home/replay/status` (retained): `{"state": "running|finished", "start": "...", "end": "...", "speed": 600, "t0_wall": "..."}`.

Twin output topic `home/twin/state` (retained): full state snapshot after each processed tick, so other consumers can use the twin without the dashboard.

## 5. Phases

### Phase 0: Scaffold

- Create the repo layout, `docker-compose.yml`, `.env.example`, Mosquitto config (listener 1883, anonymous allowed inside the compose network only).
- Add the CSV under `data/`. Mount it read-only.
- Health checks so `replay` and `twin` wait for the broker.

Accept: `docker compose up` starts all four containers and the broker accepts a test publish.

### Phase 1: Historical replay (Step 2)

Config via env: `REPLAY_START`, `REPLAY_END`, `REPLAY_SPEED`, `MQTT_HOST`.

- `sensors.yaml` maps each CSV column to sensor id, topic, unit and cadence. The replay is generic and driven by this file.
- Load rows in the chosen period. Convert each row into one reading per sensor. Skip weather readings unless minute == 0.
- Scheduling: record `t0 = time.monotonic()` once. For each reading compute `target = t0 + (T - T0) / speed` and sleep until `target`. Never sleep a fixed interval between rows, so delays do not add up.
- Publish each reading to its own topic. Readings that share a timestamp go out in the same tick.
- Log scheduling lag (actual publish time minus target) and print max and mean lag at the end.
- Publish the retained status message at start and at the end.
- Write `docs/sensors.md`: one row per sensor with topic, unit, location, periodic cadence.

Accept:
- `mosquitto_sub -t 'home/sensors/#' -v` shows 26 distinct topics.
- At speed 600 a 10-minute topic receives one message per second. Mean lag under 50 ms over a 10-minute run.
- Changing `REPLAY_SPEED` changes the rate with no code change.
- A unit test checks the timing formula with a fake clock.

### Phase 2: Representation model (Step 3)

The model is a hybrid: a graph of entities with per-entity finite state machines driven by rules. The data-driven part comes in Phase 3.

**Entities**

- `House`: energy state, current appliance and light power, forecast, alerts.
- `Room` (8): kitchen, living_room, laundry, office, bathroom, ironing_room, teen_room, parents_room. Attributes: floor, type (wet room or not), temperature, humidity, comfort state, humidity state, active events.
- `Outside`: north-wall temperature and humidity (T6, RH_6).
- `Weather`: station readings.
- `Sensor` (26): id, quantity, unit, cadence, last value, last timestamp, stale flag.

**Relations**

- `Sensor observes Room | House | Outside | Weather`
- `Room part_of House`
- `Room adjacent_to Room` (config file, see floor plan note)
- `Room exposed_to Outside`

Floor plan note: redraw the layout from Fig. 5 and Fig. 6 of the paper as a simplified SVG. Do not copy the figure image itself. Ground floor: living room, laundry, kitchen, office. Upper floor: parents room, ironing room, teen room, bathroom. Draw the unmonitored rooms (dining area, garage, room 1, room 3, game room, second bathroom) greyed out and labelled "not monitored". Keep adjacency in `twin/app/model/layout.yaml`, using two relation types read from the figures:

- `open_to` (shared air, no wall): kitchen and living room, through the unmonitored dining area.
- `shares_wall`: laundry and kitchen/dining area, parents room and ironing room, ironing room and teen room.
- The office is a separate block reached through the entrance hall. It has no direct relation to the kitchen. Model it as connected to the house only through an unmonitored hall.
- The monitored bathroom (node 5) is the smaller one, across the landing from the bedrooms. It borders the larger unmonitored bathroom and the landing, and no monitored room.
- North is on the garage side (left in both figures). Node 6 is outside on that side, above the garage roof.

Sensor accuracy note: DHT-22 accuracy is ±0.5 °C and ±3% humidity. Use that as the hysteresis band (0.5 °C, 3 humidity points) so a state never flips on a change smaller than the sensor can measure.

Outside sensor note: `outside_north/humidity` sits at exactly 1% for about 7% of the data and at 99.9% for about 4%. Mark that sensor `suspect` whenever it reads at or below 1% or at or above 99.9%, show that in the state, and do not use it in any rule.

**Derived states (rules, all thresholds in config)**

| State | Values | Rule |
|---|---|---|
| Room comfort | cold, comfortable, warm | below 18 °C, 18 to 24 °C, above 24 °C. Hysteresis of 0.5 °C to stop flicker |
| Room humidity | dry, normal, humid | below 30%, 30 to 70%, above 70% |
| Ventilate advice | on, off | humidity above 70% for 60 minutes in a row |
| Mould risk | on, off | share of the last 24 h spent above 70% is over 10%. On this data that flags 17 days in April and May. Not a 1-hour rule |
| House energy state | active, quiet, night | night: 23:00 to 06:00 and appliances below the night baseline; active: appliances above the 75th percentile for that hour of day in the training data; otherwise quiet |
| Sensor health | ok, stale, suspect | stale: no reading for more than 2 cadences of twin time. suspect: value pinned at a sensor limit (see outside sensor note) |

**Events (have a start, an end and a room)**

- `shower`: bathroom humidity rises by 8 points or more within 20 minutes. Ends when humidity falls back to within 5 points of the pre-event level, or after 2 hours.
- `cooking`: kitchen humidity rises by 5 points or more within 20 minutes, same ending rule.
- While a shower event is active and for 60 minutes after, do not count that time toward mould risk. Still show "ventilate".
- Alerts from Phase 3 are also events on `House`.

**Mechanics**

- On each MQTT message: update the sensor, then the entity it observes, then re-evaluate rules for that entity, then record any transition `{entity, attribute, from, to, ts}` in a transition log.
- Keep a rolling 24-hour buffer per sensor in memory. Persist every received reading to SQLite.
- Initial state: for a chosen `REPLAY_START`, load the 24 hours of rows before it from the archive, run them through the same update code with events muted, and take the result as the initial state. If no earlier data exists, states start as `unknown`.
- When a new replay status message arrives with a different start, reset and rebuild the initial state.
- REST: `GET /state`, `GET /rooms/{id}`, `GET /events?since=`, `GET /history/{sensor_id}?from=&to=`. WebSocket `/ws` pushes the full state after each tick, plus transitions and events as they happen.
- Write `docs/representation_model.md`: entities, variables, relations, events, transitions, and which sensor feeds which entity.

Accept:
- Unit tests for each rule with hand-made sequences, including hysteresis, the shower mute window and event end.
- Replaying 2016-04-01 to 2016-04-08 at speed 3600 produces shower events (roughly one per day, mostly evening) and no mould flag after a single shower.
- `GET /state` twin time equals the newest reading timestamp.
- Killing and restarting `replay` with a new period rebuilds the state correctly.

### Phase 3: Machine learning (Step 4)

Task: forecast `y(t)` = mean appliance energy (Wh per 10 min) over the next 60 minutes.

**Features at time t (only data up to t)**

- Appliances: current value, mean of last 1 h, mean of last 3 h, value 24 h earlier.
- Lights: current value.
- Time: hour of day (with minutes as a fraction), day of week.
- Temperatures: T6, T2. Humidity: RH_1, RH_5.

**Training**

- At twin start, train on archive rows before `REPLAY_START`. Use the last 14 days of that as validation.
- Model: `RandomForestRegressor(n_estimators=200, min_samples_leaf=5)`.
- Always compute two baselines on the same validation set: "mean of last hour" and "training mean for that hour of day". Store all three MAEs. Expect the forest to be close to the last-hour baseline. Report it as it is. Do not tune on the replay period.
- Store model, feature list, training cutoff, validation MAE and the 95th percentile of positive validation residuals in a `model_meta` record.

**Live inference**

- After each 10-minute tick, build features from the twin's buffers and predict. Write `forecast_next_hour` to `House`.
- One hour later, when the six real values have arrived, compute the realised target and the error. Store `{ts, predicted, actual, error}`.

**Alert**

- `high_usage` alert when `actual - predicted` is above the stored 95th percentile residual. Alert becomes a `House` event with start and end. Minimum gap of 1 hour between alerts.

**Drift monitor and retraining**

- Rolling 24-hour MAE of live errors. `drift_ratio = rolling_mae / validation_mae`.
- `drift_state`: ok below 1.25, watch from 1.25 to 1.5, drift when above 1.5 for 24 hours in a row.
- On drift: retrain on archive rows before the original cutoff plus everything received over MQTT so far. Recompute validation MAE and alert threshold. Cooldown of 3 days.
- Also support `RETRAIN_MODE=weekly`, which retrains every 7 days of twin time regardless of error. Measured weekly error on this data is flat, so the error trigger may fire rarely. The weekly mode guarantees the mechanism is visible in a demo.
- Expose `model_version`, `trained_until`, `validation_mae`, `rolling_mae`, `drift_state`, `last_retrain` in the state.

Accept:
- A test proves no leakage: every training row is older than `REPLAY_START`, and every retraining row is older than twin time at retrain.
- Features at time t are identical whether computed offline from the CSV or live from the buffers (test on 100 random timestamps).
- Forecast, error, alerts and drift state appear in `GET /state` and update during replay.
- A retrain happens in a full April to May replay in weekly mode and the model version increments.

### Phase 4: Dashboard (Step 5)

Single page, readable by a non-technical resident. Updates over the WebSocket, no polling, no page reloads.

- **Header:** twin time, replay speed, house state (active, quiet, night), connection indicator.
- **Floor plan (main element):** SVG with two floors. Each room is coloured by comfort state and shows temperature and humidity. Icons for shower, cooking, ventilate, mould risk. Clicking a room opens its last 24 hours of temperature and humidity.
- **Energy panel:** line chart of actual appliance energy for the last 24 hours with the forecast for the next hour and past forecasts overlaid. Alert markers on the chart.
- **Event feed:** newest first, plain language, for example "19:40 Shower detected in bathroom", "20:50 Bathroom has been humid for an hour, open a window".
- **Model panel (small):** rolling error against baseline, drift state, model version, last retrain.
- Outside conditions strip: north-wall temperature and humidity, station weather.
- Use colour plus text or icon for every state, never colour alone.

Accept:
- At speed 600 the page updates once per second with no visible lag and no memory growth over a 30-minute run.
- Reloading the page restores the current state from `GET /state` and recent history.
- Every state and event defined in Phase 2 and 3 is visible somewhere.

### Phase 5: Packaging (Step 6)

- `docker compose up --build` on a clean machine brings up everything. Dashboard on `http://localhost:8080`.
- All settings in `.env` with a documented `.env.example`: period, speed, thresholds file path, retrain mode.
- Pin image tags and Python dependency versions.
- `README.md`: what it is, one-command start, how to change period and speed, topic list, architecture diagram, how to run tests.
- Add a `make demo` (or script) that runs 2016-04-01 to 2016-04-15 at speed 3600 for a short demo.

Accept:
- Fresh clone, `cp .env.example .env`, `docker compose up --build`, dashboard is live within 2 minutes.
- `docker compose down && docker compose up` gives the same behaviour for the same settings.

## 6. Things to keep for the report later

Log these while building. They are needed for the fidelity, drift and limitations sections.

- Replay timing lag statistics.
- Forest versus both baselines, on validation and on the live replay.
- Count of each event type and each state transition over the full replay.
- Rolling error over time and every retrain with before and after error.
- Known limits: no occupancy sensor, so events and house states are inferred and cannot be checked against ground truth; weather comes from a station some distance from the house; energy is a whole-house total; the floor plan is schematic; one house, one season.

## 7. Working rules for the agent

- Build in phase order and run the acceptance checks before moving on.
- Thresholds and windows live in one config file, never as literals in code.
- All logic uses reading timestamps, never the wall clock. Only the replay scheduler uses the wall clock.
- Write tests for the timing formula, every rule, feature parity and leakage.
- Keep services small and readable. This is graded coursework and three students need to be able to explain every part.
- If a requirement in section 1 conflicts with anything else in this plan, section 1 wins.

## 8. Changes after the plan

What was built differently from, or in more detail than, the phases above.

**Floor plan (Phase 4).** The flat two-floor SVG became an isometric (2.5D) plan:

- Floor select: Ground (default), Upper or Both. Both needs a screen at least 900 px wide.
- Layers: Comfort, Temperature, Humidity and Energy, each with its own legend. Energy is a whole-house total, so the rooms stay neutral in that layer.
- Lighting from twin time:
  - Sun position from the NOAA formulas for the house's location; the compass shows north toward the garage side.
  - Cast shadows that land on a ground plane under each floor.
  - A night palette, and window glow scaled by the house's total lighting load.
- Below 600 px wide the page falls back to the flat plan (`floorplan-flat.svg`).

Lunar position and phase code exists in `dashboard/app.js` but is not drawn.

**Retraining (Phase 3), now implemented as specified.**

- Every reading received over MQTT is stored as one CSV-shaped row per tick (`TwinState.received_rows`). The muted 24-hour warm-up is not stored there, because it is archive data.
- A retrain uses archive rows before `REPLAY_START` plus received rows strictly older than twin time. The tick still arriving is incomplete, so it is left out.
- Validation MAE, both baselines and the high-usage threshold are recomputed on the last 14 days of that data. The model that goes live is then refit on all rows, so it also learns from those 14 days.
- `twin/tests/test_retrain.py` sends readings through the twin, one of them with a value that is not in the CSV. It checks that this value reaches training, that no row repeats, and that every row is older than twin time.

**Random forest uses `n_jobs=1`.** With `n_jobs=-1`, joblib worker threads disturbed Python's warning filters, and the log filled with one scikit-learn warning per prediction. With one job:

- Prediction is faster.
- A fit is about 3x slower. Because the model is fitted twice, a retrain takes about 25 s, and incoming readings wait during that time.

If that pause becomes a problem, fit in separate processes (joblib `loky`) or off the MQTT thread. Do not go back to threads.
