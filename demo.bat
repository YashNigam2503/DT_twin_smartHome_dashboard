@echo off
echo Starting Smart Home Digital Twin Demo (Speed 3600x)...
set REPLAY_START=2016-04-01 00:00:00
set REPLAY_END=2016-04-15 00:00:00
set REPLAY_SPEED=3600
docker compose up --build

