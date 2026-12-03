# Smart Home Digital Twin

A digital shadow (one-way: house to twin, no control back) of a real low-energy passive house located in Stambruges, Belgium, built for the **UvA Digital Twin Engineering** group project.

- **Users:** The people living in the house.
- **Purpose:** Show at a glance how comfortable and healthy each room is, what is happening in the house (cooking, showers, occupancy), and whether energy use is normal.
- **Data Source:** UCI "Appliances Energy Prediction" dataset (Candanedo et al., 2017) replayed over MQTT as if live.

---

## Architecture Diagram

```
CSV ──> replay ──MQTT──> mosquitto ──MQTT──> twin ──WebSocket/REST──> dashboard (Port 8080)
                                               │
                                               ├─ representation model (in memory)
                                               ├─ ML: forecast, alerts, drift monitor
                                               └─ SQLite history of received readings
```

### Components
1. **`mosquitto`**: Eclipse Mosquitto MQTT broker on port 1883 with QoS 1.
2. **`replay`**: Streams historical CSV data at configurable wall-clock speed without accumulating drift. Weather streams are emitted on the hour (minute 0).
3. **`twin`**: FastAPI + SQLite representation model. Tracks entities, spatial layout, derived states with hysteresis, events (shower, cooking), 1-hour energy forecasting, drift monitoring, and retrains.
4. **`dashboard`**: Lightweight web interface served by Nginx on `http://localhost:8080`. Features an SVG floor plan, live WebSocket telemetry, 24-hour canvas energy line charts, and event feeds. A sensor health pill in the header shows "SENSORS OK" or the number of stale/suspect sensors, and lists the affected ones underneath.

---

## One-Command Start

Ensure Docker Desktop is running, then execute:

```bash
docker compose up --build
```

Open your browser to:
**[http://localhost:8080](http://localhost:8080)**

To run a fast 15-day demo at **3600x speed** (1 hour of data per second):

```bash
# On Linux/macOS
make demo
# Or on Windows
.\demo.bat
```

To stop the system:
```bash
docker compose down
```

---

## Configuration (`.env`)

All parameters can be configured in `.env` without modifying code:

| Variable | Default Value | Description |
|---|---|---|
| `REPLAY_START` | `2016-04-01 00:00:00` | Start timestamp of replay period (naive local time) |
| `REPLAY_END` | `2016-05-27 18:00:00` | End timestamp of replay period |
| `REPLAY_SPEED` | `600` | Speedup factor (600 = 10 min data per sec; 3600 = 1 hr data per sec) |
| `MQTT_HOST` | `mosquitto` | Hostname of the MQTT broker |
| `MQTT_PORT` | `1883` | Port of the MQTT broker |
| `RETRAIN_MODE` | `weekly` | Retraining trigger mode (`weekly` or `drift`) |
| `CSV_PATH` | `data/energydata_complete.csv` | Dataset path mounted in containers |
| `THRESHOLDS_PATH`| `app/rules/thresholds.yaml` | YAML file defining all rule thresholds & hysteresis |
| `LAYOUT_PATH` | `app/model/layout.yaml` | YAML file defining building layout & room adjacencies |

---

## MQTT Sensor Topics

Every sensor stream is periodic and published to its own distinct topic under `home/sensors/`:

- **Energy Streams (10-minute cadence):**
  - `home/sensors/energy/appliances`
  - `home/sensors/energy/lights`
- **Room Streams (10-minute cadence):**
  - `home/sensors/kitchen/temperature`, `home/sensors/kitchen/humidity`
  - `home/sensors/living_room/temperature`, `home/sensors/living_room/humidity`
  - `home/sensors/laundry/temperature`, `home/sensors/laundry/humidity`
  - `home/sensors/office/temperature`, `home/sensors/office/humidity`
  - `home/sensors/bathroom/temperature`, `home/sensors/bathroom/humidity`
  - `home/sensors/outside_north/temperature`, `home/sensors/outside_north/humidity`
  - `home/sensors/ironing_room/temperature`, `home/sensors/ironing_room/humidity`
  - `home/sensors/teen_room/temperature`, `home/sensors/teen_room/humidity`
  - `home/sensors/parents_room/temperature`, `home/sensors/parents_room/humidity`
- **Weather Station Streams (60-minute cadence):**
  - `home/sensors/weather/temperature`
  - `home/sensors/weather/pressure`
  - `home/sensors/weather/humidity`
  - `home/sensors/weather/windspeed`
  - `home/sensors/weather/visibility`
  - `home/sensors/weather/dewpoint`
- **System Control & Twin Topics:**
  - `home/replay/status`: Retained replay service status (`running` / `finished`)
  - `home/twin/state`: Retained full state snapshot emitted after each tick

For full details, see [`docs/sensors.md`](docs/sensors.md) and [`docs/representation_model.md`](docs/representation_model.md).

---

## Running Automated Tests

Run the full pytest suite locally:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The test suite validates:
1. Replay timing formula and drift-free scheduling with a fake clock.
2. Representation model rules (comfort, humidity, hysteresis, ventilate advice, shower mute window, cooking, and mould risk).
3. Zero data leakage in ML training and retraining.
4. Feature extraction parity between offline DataFrame computation and live rolling buffers (tested across 100 random timestamps).
5. Drift monitor state machine and retraining triggers.
6. REST API and state representations.

