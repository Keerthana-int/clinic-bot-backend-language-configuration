import asyncio
import os
from fastapi import APIRouter, WebSocket
from google import genai
from google.genai import types

from infrastructure.config import Config
from infrastructure.logger import logger, session_context
from infrastructure.database import cache_handler
from domain.prompts_clinic import PromptServiceClinic
from services.chat_service_clinic import ChatServiceClinic
from api.chat_routes_clinic import handle_clinic_chat
from api.chat_routes_doctor import handle_doctor_chat
from infrastructure.websocket_manager import websocket_manager

router = APIRouter()

from infrastructure.llm_client import client

@router.websocket("/ws/{user_id}")
async def websocket_endpoint(
    websocket: WebSocket, 
    user_id: str, 
    is_audio: str = "true",
    language: str = "English",
    user_name: str = "User",
    patient_dob: str = "", 
    patient_gender: str = "", 
    latitude: float = None, 
    longitude: float = None,
    clinic_name: str = None,
    clinic_number: str = None,
    clinic_id: str = None,
    doctor_id: str = None
):
    """
    Main entry point that dispatches to either Clinic or Doctor bot handlers.
    Logic is split into chat_routes_clinic.py and chat_routes_doctor.py.
    """
    # Determine Bot Mode
    # If doctor_id is provided, it's a Doctor Bot session.
    # Otherwise, it's a Clinic Bot session.
    bot_mode = "doctor" if doctor_id else "clinic"
    
    await websocket.accept()
    await websocket_manager.connect(user_id, websocket)
    
    try:
        if bot_mode == "doctor":
            await handle_doctor_chat(
                websocket=websocket,
                user_id=user_id,
                client=client,
                is_audio=is_audio,
                language=language,
                user_name=user_name,
                patient_dob=patient_dob,
                patient_gender=patient_gender,
                latitude=latitude,
                longitude=longitude,
                clinic_name=clinic_name,
                clinic_number=clinic_number,
                clinic_id=clinic_id,
                doctor_id=doctor_id
            )
        else:
            await handle_clinic_chat(
                websocket=websocket,
                user_id=user_id,
                client=client,
                is_audio=is_audio,
                language=language,
                user_name=user_name,
                patient_dob=patient_dob,
                patient_gender=patient_gender,
                latitude=latitude,
                longitude=longitude,
                clinic_name=clinic_name,
                clinic_number=clinic_number,
                clinic_id=clinic_id
            )
    finally:
        websocket_manager.disconnect(user_id)

@router.get("/history/{user_id}")
async def get_session_history_endpoint(user_id: str): 
    from repositories.session_repo import SessionRepository
    doc = await SessionRepository.get_session_data(user_id)
    return doc if doc else {"history": []}

@router.websocket("/ws-form-assistant/{user_id}")
async def websocket_form_assistant(websocket: WebSocket, user_id: str):
    """
    Dedicated WebSocket for Form Filling Assistant.
    """
    await websocket.accept()
    logger.info(f"--- FORM WS CONNECTED: User={user_id} ---")
    
    from services.form_tools import FormToolService
    system_instruction = PromptServiceClinic.get_form_filler_system_instruction()
    
    config_args = {
        "model": Config.MODEL_NAME, 
        "config": types.LiveConnectConfig(
            response_modalities=["AUDIO"], 
            input_audio_transcription={},
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Zephyr")
                )
            ),
            system_instruction=system_instruction,
            tools=[FormToolService.get_tool_definition()]
        )
    }

    try:
        async with client.aio.live.connect(**config_args) as session:
            logger.info(f"Gemini Form Session Established for {user_id}.")

            # Form Assistant uses Clinic logic for now
            t_receive = asyncio.create_task(ChatServiceClinic.form_assistant_client_to_agent(websocket, session))
            t_send = asyncio.create_task(ChatServiceClinic.form_assistant_agent_to_client(websocket, session))

            try:
                done, pending = await asyncio.wait(
                    [t_receive, t_send], 
                    return_when=asyncio.FIRST_COMPLETED
                )

                for task in pending:
                    task.cancel()
                
                for task in done:
                    if task.exception():
                        raise task.exception()
                        
            except asyncio.CancelledError:
                logger.info(f"Form Session Cancelled for {user_id}.")
                t_receive.cancel()
                t_send.cancel()
                raise

    except Exception as e:
        logger.error(f"Form Endpoint Error: {e}")
    finally:
        logger.info(f"--- FORM WS CLOSED: User={user_id} ---")
