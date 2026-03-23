import asyncio
import os
from fastapi import WebSocket, WebSocketDisconnect
from websockets.exceptions import ConnectionClosed, ConnectionClosedError
from google.genai import types

from infrastructure.config import Config
from infrastructure.logger import logger, session_context
from infrastructure.database import cache_handler
from domain.prompts_clinic import PromptServiceClinic
from services.tool_service_clinic import ToolServiceClinic
from services.chat_service_clinic import ChatServiceClinic
from repositories.session_repo import SessionRepository
from services.upload_service import UploadService
from services.utils import calculate_age
from domain.models import RetryState

async def handle_clinic_chat(
    websocket: WebSocket, 
    user_id: str, 
    client,
    is_audio: str = "true",
    language: str = "English",
    user_name: str = "User",
    patient_dob: str = "", 
    patient_gender: str = "", 
    latitude: float = None, 
    longitude: float = None,
    clinic_name: str = None,
    clinic_number: str = None,
    clinic_id: str = None
):
    """
    Primary entry point for the Clinic Bot Voice AI session.
    Separated logic from original Clinic Bot.
    """
    # Set session context for correct logging
    session_context.set(user_id)
    
    patient_age = calculate_age(patient_dob)
    logger.info(f"--- CLINIC WS CONNECTED: User={user_id} ---")

    # Initialize/Update Session Metadata
    SessionRepository.update_session_metadata(
        session_id=user_id,
        patient_name=user_name,
        patient_dob=patient_dob,
        patient_gender=patient_gender,
        latitude=latitude,
        longitude=longitude,
        clinic_name=clinic_name or Config.CLINIC_NAME,
        clinic_number=clinic_number,
        clinic_id=clinic_id if clinic_id else Config.CLINIC_ID,
        bot_mode="clinic"
    )

    resume_handle = await cache_handler.get_value(f"handle:{user_id}")
    
    # --- SYNC CLINIC DATA ---
    await ToolServiceClinic.sync_clinic_data_to_cache(cache_handler, clinic_id)
    
    target_clinic = ToolServiceClinic._normalize_clinic_id(clinic_id)
    doctor_db = await cache_handler.get_value(f"clinic:{target_clinic}:doctors")
    if not doctor_db:
        doctor_db = await cache_handler.get_value("global:doctors")
    
    # --- FETCH DYNAMIC CLINIC DETAILS ---
    clinic_details = await ToolServiceClinic.get_clinic_details(clinic_id)
    
    # Resolve dynamic clinic name from API
    if clinic_details:
        clinic_name = clinic_name or clinic_details.get("name")
        clinic_number = clinic_number or clinic_details.get("phone")
        clinic_working_hours = clinic_details.get("hours")
    else:
        clinic_working_hours = None

    modality = "AUDIO" if is_audio == "true" else "TEXT"
    
    config_args = {
        "model": Config.MODEL_NAME,
        "config": types.LiveConnectConfig(
            response_modalities=[modality],
            realtime_input_config={
                "automatic_activity_detection": {
                    "disabled": False, 
                    "silence_duration_ms": 500,
                }
            } if modality == "AUDIO" else None,
            input_audio_transcription={} if modality == "AUDIO" else None,
            output_audio_transcription={} if modality == "AUDIO" else None,
            system_instruction=PromptServiceClinic.get_system_instruction(
                clinic_name or Config.CLINIC_NAME or "the clinic", doctor_db, language, user_name,
                patient_dob, str(patient_age), patient_gender, latitude=latitude, longitude=longitude,
                clinic_phone=clinic_number, clinic_working_hours=clinic_working_hours
            ),
            tools=[ToolServiceClinic.get_tools_definition()],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Zephyr")
                ),
                language_code="en-IN" if language == "English" else None
            ) if modality == "AUDIO" else None,
            session_resumption=types.SessionResumptionConfig(handle=resume_handle) if resume_handle else None,
        )
    }

    retry_state = RetryState() 

    try:
        while True:
            resume_handle = await cache_handler.get_value(f"handle:{user_id}")
            if resume_handle:
                logger.info(f"Resuming clinic session for {user_id} with handle.")
                config_args["config"].session_resumption = types.SessionResumptionConfig(handle=resume_handle)
                retry_state.first_run = False

            try:
                async with client.aio.live.connect(**config_args) as session:
                    logger.info(f"Gemini Clinic Session Established for {user_id}.")
                    
                    await ChatServiceClinic.replay_last_message(session, retry_state)

                    t_agent = asyncio.create_task(ChatServiceClinic.agent_to_client_messaging(websocket, session, user_id, ToolServiceClinic, language, retry_state))
                    t_client = asyncio.create_task(ChatServiceClinic.client_to_agent_loop(websocket, session, user_id, ToolServiceClinic, language, retry_state))

                    try:
                        done, pending = await asyncio.wait(
                            [t_agent, t_client],
                            return_when=asyncio.FIRST_COMPLETED
                        )
                        
                        for task in pending:
                            logger.info(f"Cancelling pending task for clinic user {user_id}")
                            task.cancel()
                            try:
                                await task
                            except asyncio.CancelledError:
                                pass
                        
                        for task in done:
                            if task.exception():
                                raise task.exception()

                        break

                    except asyncio.CancelledError:
                        logger.info(f"[Clinic WS] Shutdown/Cancellation for {user_id}.")
                        t_agent.cancel()
                        t_client.cancel()
                        raise

            except (ConnectionClosed, ConnectionClosedError) as e:
                logger.warning(f"Gemini Clinic Connection Lost for {user_id}: {e}. Retrying in 1s...")
                await asyncio.sleep(1)
                continue
                
            except WebSocketDisconnect:
                logger.info(f"Clinic Client {user_id} disconnected gracefully.")
                break
                
            except Exception as e:
                logger.error(f"Fatal Clinic Session Error for {user_id}: {e}")
                break

    except Exception as e:
         logger.error(f"Unhandled Clinic WebSocket Error: {e}")
    finally:
        logger.info(f"--- CLINIC WS CLOSED: User={user_id} ---")
        try:
            session_data = await SessionRepository.get_session_data(user_id)
            if session_data:
                from datetime import datetime
                session_data["ended_at"] = datetime.utcnow().isoformat()
                await UploadService.upload_session_data_safe(user_id, session_data)
        except Exception as e:
            logger.error(f"Failed to trigger clinic session upload for {user_id}: {e}")
