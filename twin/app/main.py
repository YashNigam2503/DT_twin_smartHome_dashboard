import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import logging
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.store import SQLiteStore
from app.model.state import TwinState
from app.ml.pipeline import MLModelManager
from app.ml.drift import DriftMonitor
from app.mqtt_client import TwinMQTTClient
from app.api import create_router, ws_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [Twin] %(message)s"
)
logger = logging.getLogger("twin.main")

# Global instances
store: SQLiteStore = None
ml_manager: MLModelManager = None
drift_monitor: DriftMonitor = None
twin_state: TwinState = None
mqtt_client: TwinMQTTClient = None


def parse_timestamp(ts_str: str) -> datetime:
    ts_str = ts_str.strip().strip('"').strip("'")
    if "T" in ts_str:
        return datetime.fromisoformat(ts_str)
    return datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global store, ml_manager, drift_monitor, twin_state, mqtt_client

    logger.info("Initializing Smart Home Digital Twin Service...")

    # 1. SQLite Store
    store = SQLiteStore(settings.DB_PATH)

    # 2. ML Model Manager & Drift Monitor
    ml_manager = MLModelManager()
    drift_monitor = DriftMonitor(
        retrain_mode=settings.RETRAIN_MODE,
        thresholds=settings.thresholds
    )

    replay_start_dt = parse_timestamp(settings.REPLAY_START)
    drift_monitor.initialize_schedule(replay_start_dt)

    # Train initial model on historical archive (rows before REPLAY_START)
    try:
        if os.path.exists(settings.CSV_PATH):
            ml_manager.train_on_archive(settings.CSV_PATH, replay_start_dt)
        else:
            logger.warning(f"CSV file not found at {settings.CSV_PATH}. ML model starting with defaults.")
    except Exception as e:
        logger.error(f"Failed to train ML model on archive: {e}", exc_info=True)

    # 3. Twin Representation Model State
    twin_state = TwinState(
        thresholds=settings.thresholds,
        layout=settings.layout,
        store=store,
        ml_manager=ml_manager,
        drift_monitor=drift_monitor,
    )
    twin_state.replay_start = replay_start_dt   # retraining's archive cutoff

    # 4. Bootstrap 24-hour initial state from archive (with events muted)
    try:
        if os.path.exists(settings.CSV_PATH):
            twin_state.bootstrap_initial_state(settings.CSV_PATH, replay_start_dt)
    except Exception as e:
        logger.error(f"Failed to bootstrap initial state: {e}", exc_info=True)

    # 5. Connect WebSocket broadcaster
    loop = asyncio.get_running_loop()

    def sync_broadcast_hook(state_dict):
        # MQTT broadcast
        if mqtt_client:
            mqtt_client.broadcast_state_snapshot(state_dict)
        # WebSocket broadcast (safe call from worker thread into asyncio loop)
        asyncio.run_coroutine_threadsafe(
            ws_manager.broadcast({"type": "state_snapshot", "data": state_dict}),
            loop
        )

    twin_state.on_state_tick = sync_broadcast_hook

    # 6. Start MQTT Client
    mqtt_client = TwinMQTTClient(
        twin_state=twin_state,
        mqtt_host=settings.MQTT_HOST,
        mqtt_port=settings.MQTT_PORT
    )
    mqtt_client.start()

    logger.info("Twin service is fully initialized and operational.")
    yield

    logger.info("Shutting down Twin service...")
    if mqtt_client:
        mqtt_client.stop()


app = FastAPI(title="Smart Home Digital Twin", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routes at module level so Starlette builds the routing table properly
router = create_router(lambda: twin_state, lambda: store)
app.include_router(router)
