# Sensor Streams Documentation

This document describes all 26 distinct sensor streams monitored in the Smart Home Digital Twin.
Every sensor has its own dedicated data stream and MQTT topic with one message per reading.
All streams are **periodic** (polled/averaged on a fixed cadence); none of the sensors are event-based.

## Sensor Stream Catalog

| Column in Dataset | Sensor ID | MQTT Topic | Location | Measured Quantity | Unit | Cadence | Nature | Notes |
|---|---|---|---|---|---|---|---|---|
| `Appliances` | `energy/appliances` | `home/sensors/energy/appliances` | Whole house | Electric energy (appliances) | Wh | 10 min | Periodic | Sub-metered plug-in and kitchen appliances (M-Bus) |
| `lights` | `energy/lights` | `home/sensors/energy/lights` | Whole house | Electric energy (lighting) | Wh | 10 min | Periodic | Sub-metered lighting fixtures (M-Bus); proxy for occupancy |
| `T1` | `kitchen/temperature` | `home/sensors/kitchen/temperature` | Kitchen | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor (accuracy ±0.5 °C) |
| `RH_1` | `kitchen/humidity` | `home/sensors/kitchen/humidity` | Kitchen | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor (accuracy ±3%) |
| `T2` | `living_room/temperature` | `home/sensors/living_room/temperature` | Living room | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor |
| `RH_2` | `living_room/humidity` | `home/sensors/living_room/humidity` | Living room | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor |
| `T3` | `laundry/temperature` | `home/sensors/laundry/temperature` | Laundry room | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor, adjacent to garage |
| `RH_3` | `laundry/humidity` | `home/sensors/laundry/humidity` | Laundry room | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor |
| `T4` | `office/temperature` | `home/sensors/office/temperature` | Office | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor |
| `RH_4` | `office/humidity` | `home/sensors/office/humidity` | Office | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor |
| `T5` | `bathroom/temperature` | `home/sensors/bathroom/temperature` | Bathroom | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor (node 5, upper floor) |
| `RH_5` | `bathroom/humidity` | `home/sensors/bathroom/humidity` | Bathroom | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor |
| `T6` | `outside_north/temperature` | `home/sensors/outside_north/temperature` | Outside (north wall) | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor mounted outside above garage |
| `RH_6` | `outside_north/humidity` | `home/sensors/outside_north/humidity` | Outside (north wall) | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor; marked suspect if <=1% or >=99.9% |
| `T7` | `ironing_room/temperature` | `home/sensors/ironing_room/temperature` | Ironing room | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor |
| `RH_7` | `ironing_room/humidity` | `home/sensors/ironing_room/humidity` | Ironing room | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor |
| `T8` | `teen_room/temperature` | `home/sensors/teen_room/temperature` | Teenager room | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor |
| `RH_8` | `teen_room/humidity` | `home/sensors/teen_room/humidity` | Teenager room | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor |
| `T9` | `parents_room/temperature` | `home/sensors/parents_room/temperature` | Parents room | Temperature | °C | 10 min | Periodic | ZigBee DHT-22 sensor |
| `RH_9` | `parents_room/humidity` | `home/sensors/parents_room/humidity` | Parents room | Relative Humidity | % | 10 min | Periodic | ZigBee DHT-22 sensor |
| `T_out` | `weather/temperature` | `home/sensors/weather/temperature` | Chièvres Airport | Outdoor Temperature | °C | 60 min | Periodic | Weather station ~12 km away; streamed on minute 0 only |
| `Press_mm_hg` | `weather/pressure` | `home/sensors/weather/pressure` | Chièvres Airport | Barometric Pressure | mmHg | 60 min | Periodic | Streamed on minute 0 only |
| `RH_out` | `weather/humidity` | `home/sensors/weather/humidity` | Chièvres Airport | Outdoor Humidity | % | 60 min | Periodic | Streamed on minute 0 only |
| `Windspeed` | `weather/windspeed` | `home/sensors/weather/windspeed` | Chièvres Airport | Wind Speed | m/s | 60 min | Periodic | Streamed on minute 0 only |
| `Visibility` | `weather/visibility` | `home/sensors/weather/visibility` | Chièvres Airport | Visibility | km | 60 min | Periodic | Streamed on minute 0 only |
| `Tdewpoint` | `weather/dewpoint` | `home/sensors/weather/dewpoint` | Chièvres Airport | Dew Point | °C | 60 min | Periodic | Streamed on minute 0 only |

## Dropped Columns
- `rv1` and `rv2`: Random noise variables introduced in the original dataset for Boruta/variable filtering experiments. Dropped from replay and modeling.

