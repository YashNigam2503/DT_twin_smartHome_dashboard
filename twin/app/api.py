from datetime import datetime
import json
import logging
from typing import Any, Callable, Dict, List, Optional, Set, Union
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect

from app.model.state import TwinState
from app.store import SQLiteStore

logger = logging.getLogger("api")


class ConnectionManager:
    def __init__(self):
        self.active_connections: Set[WebSocket] = set()

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.add(websocket)

    def disconnect(self, websocket: WebSocket):
        self.active_connections.discard(websocket)

    async def broadcast(self, message: Dict[str, Any]):
        msg_str = json.dumps(message)
        dead = []
        for connection in list(self.active_connections):
            try:
                await connection.send_text(msg_str)
            except Exception:
                dead.append(connection)
        for d in dead:
            self.active_connections.discard(d)


ws_manager = ConnectionManager()


def create_router(
    twin_state_provider: Union[TwinState, Callable[[], Optional[TwinState]]],
    store_provider: Union[SQLiteStore, Callable[[], Optional[SQLiteStore]]]
) -> APIRouter:
    router = APIRouter()

    def get_state_obj() -> TwinState:
        obj = twin_state_provider() if callable(twin_state_provider) else twin_state_provider
        if obj is None:
            raise HTTPException(status_code=503, detail="Twin service is initializing...")
        return obj

    def get_store_obj() -> SQLiteStore:
        obj = store_provider() if callable(store_provider) else store_provider
        if obj is None:
            raise HTTPException(status_code=503, detail="Storage service is initializing...")
        return obj

    @router.get("/state")
    def get_state():
        state = get_state_obj()
        return state.get_full_state_dict()

    @router.get("/rooms/{room_id}")
    def get_room(room_id: str):
        state = get_state_obj()
        if room_id not in state.rooms:
            raise HTTPException(status_code=404, detail=f"Room '{room_id}' not found.")
        room = state.rooms[room_id]
        return {
            "room": room.model_dump(),
            "temperature_history": [
                {"ts": t.isoformat(), "value": v}
                for t, v in state.buffers_24h.get(f"{room_id}/temperature", [])
            ],
            "humidity_history": [
                {"ts": t.isoformat(), "value": v}
                for t, v in state.buffers_24h.get(f"{room_id}/humidity", [])
            ]
        }

    @router.get("/events")
    def get_events(since: Optional[str] = Query(None, description="ISO timestamp")):
        store = get_store_obj()
        return store.get_events(since=since, limit=100)

    @router.get("/history/{sensor_id:path}")
    def get_history(
        sensor_id: str,
        from_ts: Optional[str] = Query(None, alias="from"),
        to_ts: Optional[str] = Query(None, alias="to"),
        limit: int = Query(1000, le=5000)
    ):
        store = get_store_obj()
        readings = store.get_history(sensor_id=sensor_id, from_ts=from_ts, to_ts=to_ts, limit=limit)
        return {"sensor_id": sensor_id, "count": len(readings), "readings": readings}

    @router.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket):
        await ws_manager.connect(websocket)
        try:
            # Immediately send initial state if available
            try:
                state = get_state_obj()
                initial_state = state.get_full_state_dict()
                await websocket.send_text(json.dumps({
                    "type": "state_snapshot",
                    "data": initial_state
                }))
            except Exception as e:
                logger.warning(f"Initial state not yet ready for WS client: {e}")

            # Keep connection open for client messages (heartbeats, ping, etc.)
            while True:
                data = await websocket.receive_text()
                if data == "ping":
                    await websocket.send_text("pong")
        except WebSocketDisconnect:
            ws_manager.disconnect(websocket)
        except Exception as e:
            logger.warning(f"WebSocket client error: {e}")
            ws_manager.disconnect(websocket)

    return router
