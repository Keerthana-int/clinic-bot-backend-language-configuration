from typing import Dict
from fastapi import WebSocket
from infrastructure.logger import logger

class WebSocketManager:
    """
    Manages active WebSocket connections to allow sending messages 
    from other parts of the application (like HTTP endpoints) 
    to specific users connected via WebSocket.
    """
    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}

    async def connect(self, user_id: str, websocket: WebSocket):
        """Registers a new WebSocket connection."""
        self.active_connections[user_id] = websocket
        logger.info(f"[WS-MANAGER] Registered connection for {user_id}. Total: {len(self.active_connections)}")

    def disconnect(self, user_id: str):
        """Unregisters a WebSocket connection."""
        if user_id in self.active_connections:
            del self.active_connections[user_id]
            logger.info(f"[WS-MANAGER] Unregistered connection for {user_id}. Total: {len(self.active_connections)}")

    async def send_json(self, user_id: str, data: dict):
        """Sends a JSON message to a specific user's WebSocket if it exists."""
        if user_id in self.active_connections:
            websocket = self.active_connections[user_id]
            try:
                await websocket.send_json(data)
                # Use data.get('status_code') or data.get('status') for cleaner logs
                status = data.get('status_code') or data.get('status') or "Sent"
                logger.info(f"[WS-MANAGER] Sent message to {user_id}: {status}")
            except Exception as e:
                logger.error(f"[WS-MANAGER] Failed to send message to {user_id}: {e}")
                self.disconnect(user_id)
        else:
            logger.warning(f"[WS-MANAGER] No active connection for {user_id}")

# Global instance
websocket_manager = WebSocketManager()
