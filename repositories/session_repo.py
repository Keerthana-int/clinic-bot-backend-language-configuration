import os
import json
from datetime import datetime
from typing import Dict
from infrastructure.logger import logger
from infrastructure.config import Config
from domain.models import SessionData, SessionLogEntry, TurnStats

class SessionRepository:
    # Storage using Pydantic model
    ACTIVE_SESSIONS: Dict[str, SessionData] = {}

    @staticmethod
    async def log_event(session_id: str, event_type: str, content: str = "",tool_details:dict = {}, metadata: dict = {}):
        """
        Captures conversation events in a local buffer using Pydantic models.
        """
        # Initialize session if not exists
        if session_id not in SessionRepository.ACTIVE_SESSIONS:
            SessionRepository.ACTIVE_SESSIONS[session_id] = SessionData(
                session_id=session_id,
                clinic_id=Config.CLINIC_ID,
                created_at=datetime.utcnow().isoformat(),
                history=[]
            )

        log_entry = SessionLogEntry(
            timestamp=datetime.utcnow().isoformat(),
            event_type=event_type,
            role=SessionRepository._map_role(event_type),
            text=content,
            tool_details = tool_details or {},
            metadata=metadata or {}
        )

        SessionRepository.ACTIVE_SESSIONS[session_id].history.append(log_entry)

        # --- INCREMENTAL FILE LOGGING ---
        try:
            log_dir = "cache"
            if not os.path.exists(log_dir):
                os.makedirs(log_dir)
            
            file_path = f"{log_dir}/{session_id}.json"
            
            # Use write mode to overwrite with full indented JSON
            with open(file_path, "w", encoding="utf-8") as f:
                session_data = SessionRepository.ACTIVE_SESSIONS[session_id].dict() if hasattr(SessionRepository.ACTIVE_SESSIONS[session_id], "dict") else SessionRepository.ACTIVE_SESSIONS[session_id]
                f.write(json.dumps(session_data, default=str, indent=4))
                
        except Exception as e:
            logger.error(f"Failed to write incremental log for {session_id}: {e}")

    @staticmethod
    def update_session_metadata(session_id: str, **kwargs):
        """Updates session metadata fields (patient info, clinic info, etc.)"""
        # Ensure session exists
        if session_id not in SessionRepository.ACTIVE_SESSIONS:
            SessionRepository.ACTIVE_SESSIONS[session_id] = SessionData(
                session_id=session_id,
                clinic_id=Config.CLINIC_ID,
                created_at=datetime.utcnow().isoformat(),
                history=[]
            )
        
        session = SessionRepository.ACTIVE_SESSIONS[session_id]
        
        # Update fields if provided
        for key, value in kwargs.items():
            if hasattr(session, key) and value is not None:
                setattr(session, key, value)
        
        # Force a log write to save these changes immediately
        # We can reuse the file writing logic by logging a 'system' event or extracting it.
        # But simpler is to replicate the write logic or trigger a dummy event.
        # Let's just write the file directly here to ensure metadata is saved at start.
        try:
            log_dir = "cache"
            if not os.path.exists(log_dir):
                os.makedirs(log_dir)
            
            file_path = f"{log_dir}/{session_id}.json"
            
            with open(file_path, "w", encoding="utf-8") as f:
                session_data = session.dict() if hasattr(session, "dict") else session
                f.write(json.dumps(session_data, default=str, indent=4))
        except Exception as e:
            logger.error(f"Failed to save initial metadata for {session_id}: {e}")



    @staticmethod
    def get_last_usage_metadata(session_id: str) -> dict:
        """Retrieves the last recorded usage metadata for the session."""
        session = SessionRepository.ACTIVE_SESSIONS.get(session_id)
        if session:
            for entry in reversed(session.history):
                if entry.metadata:
                    return entry.metadata
        return {}

    @staticmethod
    def _map_role(event_type: str) -> str:
        """Maps internal event types to standard chat roles."""
        mapping = {
            "user_message": "user",
            "model_message": "model",
            "tool":"tool",
            "No Response":"Null Output",
            "tool_call": "tool_call",
            "tool_result": "tool_result",
            "system": "system"
        }
        return mapping.get(event_type, "system")

    @staticmethod
    async def get_session_data(session_id: str) -> dict:
        """
        Retrieves currently buffered session data as a dict.
        """
        session = SessionRepository.ACTIVE_SESSIONS.get(session_id)
        if session:
            # pass # logger.debug(f"[Repo] Retrieved session data for {session_id}.")
            # Convert to dict for upload compatibility
            return session.dict()  # or model_dump() in v2
        else:
            logger.warning(f"[Repo] No session data found for {session_id}")
            return None

    @staticmethod
    def clear_session(session_id: str):
        """
        Removes session data from memory.
        """
        if session_id in SessionRepository.ACTIVE_SESSIONS:
            del SessionRepository.ACTIVE_SESSIONS[session_id]
            logger.info(f"[Repo] Cleared session data for {session_id}")
