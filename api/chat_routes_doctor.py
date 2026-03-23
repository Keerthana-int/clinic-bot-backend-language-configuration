import asyncio
import os
from fastapi import WebSocket, WebSocketDisconnect
from websockets.exceptions import ConnectionClosed, ConnectionClosedError
from google.genai import types

from infrastructure.config import Config
from infrastructure.logger import logger, session_context
from infrastructure.database import cache_handler
from domain.prompts_doctor import PromptServiceDoctor
from services.tool_service_doctor import ToolServiceDoctor
from services.chat_service_doctor import ChatServiceDoctor
from repositories.session_repo import SessionRepository
from services.upload_service import UploadService
from services.utils import calculate_age
from domain.models import RetryState

async def handle_doctor_chat(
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
    clinic_id: str = None,
    doctor_id: str = None
):
    """
    Primary entry point for the Doctor Bot Voice AI session.
    Separated logic from original Doctor Bot.
    """
    # Set session context for correct logging
    session_context.set(user_id)
    
    doctor_id = doctor_id or Config.DOCTOR_ID
    
    patient_age = calculate_age(patient_dob)
    logger.info(f"--- DOCTOR WS CONNECTED: User={user_id} ---")

    # Initialize/Update Session Metadata
    SessionRepository.update_session_metadata(
        session_id=user_id,
        patient_name=user_name,
        patient_dob=patient_dob,
        patient_gender=patient_gender,
        latitude=latitude,
        longitude=longitude,
        clinic_name=clinic_name or Config.CLINIC_NAME,
        clinic_number=clinic_number or Config.DEFAULT_CLINIC_PHONE_NUMBER,
        clinic_id=clinic_id if clinic_id else Config.CLINIC_ID,
        doctor_id=doctor_id,
        bot_mode="doctor"
    )

    resume_handle = await cache_handler.get_value(f"handle:{user_id}")
    
    # --- SYNC DOCTOR DATA ---
    await ToolServiceDoctor.sync_doctor_data_to_cache(cache_handler, doctor_id)
    
    doctor_data = None
    if doctor_id:
        doctor_data = await cache_handler.get_value(f"doctor:{doctor_id}:details")
        
        if doctor_data:
            # Update session with doctor_name
            SessionRepository.update_session_metadata(
                session_id=user_id,
                doctor_name=doctor_data.get("name") or doctor_data.get("doctor_name")
            )
            
    # Attempt to set mobile_number from user_id if it looks valid
    if user_id and user_id.isdigit() and len(user_id) >= 10:
        SessionRepository.update_session_metadata(session_id=user_id, mobile_number=user_id)
    
    # Resolve Clinic Name from Doctor Details if not provided
    if not clinic_name and doctor_data and doctor_data.get("clinics"):
        clinic_name = doctor_data["clinics"][0].get("clinic_name")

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
            system_instruction=PromptServiceDoctor.get_system_instruction(
                clinic_name or Config.CLINIC_NAME or "the clinic", doctor_data, language, user_name,
                patient_dob, str(patient_age), patient_gender, latitude=latitude, longitude=longitude
            ),
            tools=[ToolServiceDoctor.get_tools_definition()],
            generation_config={
                "temperature": 0.3,
                "top_p": 0.8,
            },
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Zephyr")
                )
            ) if modality == "AUDIO" else None,
            session_resumption=types.SessionResumptionConfig(handle=resume_handle) if resume_handle else None,
        )
    }

    retry_state = RetryState() 

    try:
        while True:
            resume_handle = await cache_handler.get_value(f"handle:{user_id}")
            if resume_handle:
                logger.info(f"Resuming doctor session for {user_id} with handle.")
                config_args["config"].session_resumption = types.SessionResumptionConfig(handle=resume_handle)
                retry_state.first_run = False

            try:
                async with client.aio.live.connect(**config_args) as session:
                    logger.info(f"Gemini Doctor Session Established for {user_id}.")
                    
                    await ChatServiceDoctor.replay_last_message(session, retry_state)

                    t_agent = asyncio.create_task(ChatServiceDoctor.agent_to_client_messaging(websocket, session, user_id, ToolServiceDoctor, language, retry_state))
                    t_client = asyncio.create_task(ChatServiceDoctor.client_to_agent_loop(websocket, session, user_id, ToolServiceDoctor, language, retry_state))

                    try:
                        done, pending = await asyncio.wait(
                            [t_agent, t_client],
                            return_when=asyncio.FIRST_COMPLETED
                        )
                        
                        for task in pending:
                            logger.info(f"Cancelling pending task for doctor user {user_id}")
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
                        logger.info(f"[Doctor WS] Shutdown/Cancellation for {user_id}.")
                        t_agent.cancel()
                        t_client.cancel()
                        raise

            except (ConnectionClosed, ConnectionClosedError) as e:
                logger.warning(f"Gemini Doctor Connection Lost for {user_id}: {e}. Retrying in 1s...")
                await asyncio.sleep(1)
                continue
                
            except WebSocketDisconnect:
                logger.info(f"Doctor Client {user_id} disconnected gracefully.")
                break
                
            except Exception as e:
                logger.error(f"Fatal Doctor Session Error for {user_id}: {e}")
                break

    except Exception as e:
         logger.error(f"Unhandled Doctor WebSocket Error: {e}")
    finally:
        logger.info(f"--- DOCTOR WS CLOSED: User={user_id} ---")
        try:
            session_data = await SessionRepository.get_session_data(user_id)
            if session_data:
                from datetime import datetime
                session_data["ended_at"] = datetime.utcnow().isoformat()
                await UploadService.upload_session_data_safe(user_id, session_data)
        except Exception as e:
            logger.error(f"Failed to trigger doctor session upload for {user_id}: {e}")
