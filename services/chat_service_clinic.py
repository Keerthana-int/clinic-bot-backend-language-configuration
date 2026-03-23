import json
import asyncio
import base64
import random
import os
import io
import librosa
import soundfile as sf
from google.genai import types
from infrastructure.logger import logger
from infrastructure.database import cache_handler
from repositories.session_repo import SessionRepository

from services.utils import calculate_turn_cost
from services.audio_service import AudioService
from domain.models import (
    DoctorCarouselResponse, SlotResponse, ValidationResponse, 
    ConsultationTypesResponse, MeetingTypesResponse, BookingConfirmationResponse,
    ToolErrorResponse, SessionTotals, RetryState, WebSocketMessage, ToolInfo,
    DoctorUIModel, SlotCard, BookingConfirmationUIModel,
    ToolUsed, ToolFunctionCall, ToolResult, ClinicOptionsResponse
)
from fastapi import WebSocketDisconnect
from websockets.exceptions import ConnectionClosed
from infrastructure.config import Config

class ChatServiceClinic:
    # Removed static hello_audio_bytes and initialize_audio_assets
    
    @staticmethod
    async def store_pending_message(user_id: str, message: str):
        """Stores a message in the cache for later retrieval."""
        key = f"pending_messages:{user_id}"
        try:
            current = await cache_handler.get_value(key)
            if not isinstance(current, list):
                current = []
            current.append(message)
            await cache_handler.set_value(key, current, ttl=86400) # 24h retention
            logger.info(f"Stored pending message for {user_id}. Queue size: {len(current)}")
        except Exception as e:
            logger.error(f"Failed to store pending message for {user_id}: {e}")

    @staticmethod
    async def safe_send_text(websocket, message: str, user_id: str):
        """Attempts to send a message, buffering it if the connection fails."""
        try:
            await websocket.send_text(message)
        except Exception as e:
            logger.warning(f"Failed to send to {user_id}: {e}. Storing offline.")
            await ChatServiceClinic.store_pending_message(user_id, message)

    @staticmethod
    async def process_pending_messages(websocket, user_id: str):
        """Resends any buffered messages for the user."""
        key = f"pending_messages:{user_id}"
        try:
            messages = await cache_handler.get_value(key)
            if messages and isinstance(messages, list):
                logger.info(f"Resending {len(messages)} offline messages to {user_id}")
                await cache_handler.remove_key(key)
                for msg in messages:
                    await ChatServiceClinic.safe_send_text(websocket, msg, user_id)
        except Exception as e:
            logger.error(f"Error processing pending messages for {user_id}: {e}")

    @staticmethod
    async def replay_last_message(session, retry_state: RetryState):
        """Replays the last pending message if the session crashed before response."""
        if retry_state and retry_state.last_msg:
            msg = retry_state.last_msg
            logger.info(f"Replaying last message for user due to restart: {msg.get('mime_type')}")
            try:
                if msg.get("mime_type", "").startswith("audio/"):
                    await session.send_realtime_input(
                        audio=types.Blob(data=base64.b64decode(msg["data"]), mime_type=msg["mime_type"])
                    )
                elif msg.get("mime_type") == "text/plain":
                    await session.send_client_content(
                        turns=[{"role": "user", "parts": [{"text": msg["data"]}]}], 
                        turn_complete=True
                    )
                elif msg.get("mime_type") == "application/json":
                    tool_data = msg['data']
                    tool_name = tool_data['name']
                    tool_id = tool_data['id']
                    if 'response' in tool_data:
                        result = tool_data['response']
                    else:
                        result = {"error": tool_data.get('error', 'Unknown error.')}
                    
                    response = types.FunctionResponse(id=tool_id, name=tool_name, response=result)
                    await session.send_tool_response(function_responses=[response])
            except Exception as e:
                 logger.error(f"Failed to replay message: {e}")

    @staticmethod
    async def agent_to_client_messaging(websocket, session, user_id: str, tool_service, language: str = "English", retry_state: RetryState = None):
        """
        Main loop for handling messages from Gemini Agent to Client.
        Orchestrates session updates, usage stats, content delivery, and tool calls.
        """
        session_totals = SessionTotals()
        tool_info = ToolInfo()
        
        if retry_state is None:
             retry_state = RetryState()

        # Process pending messages on reconnect
        await ChatServiceClinic.process_pending_messages(websocket, user_id)

        try:
            model_ai_text = ""
            user_text = ""
            suppress_next_audio = False
            
            while True:  
                try:
                    async for event in session.receive():
                        # 1. Handle Session Resumption Update
                        await ChatServiceClinic._handle_session_update(event, user_id)
                        
                        server_content = event.server_content
                        # PRE-SCAN: Check for Tool Calls to update suppression state BEFORE processing audio
                        if event.tool_call:
                             for call in event.tool_call.function_calls:
                                 if call.name == 'show_booking_confirmation':
                                     logger.info(f"[Pre-Scan] Booking Confirmation Detected. Activating Audio Suppression for {user_id}")
                                     suppress_next_audio = True

                        if server_content:
                            # 2. Handle Audio, Text, and Transcriptions (Content first)
                            # Combine local suppression flag with retry_state flag
                            is_suppressed = suppress_next_audio or (retry_state and retry_state.force_suppress_audio)
                            
                            model_ai_text, user_text = await ChatServiceClinic._handle_server_content(
                                server_content, user_id, websocket, retry_state, model_ai_text,user_text, 0, suppress_audio=is_suppressed
                            )

                            # 3. Handle Usage and Statistics (Signal last)
                            usage_flag,model_ai_text, user_text,tool_info, session_totals = await ChatServiceClinic._handle_usage_and_stats(
                                event, server_content, user_id, websocket, session_totals, model_ai_text, user_text, tool_info
                            )
                            
                            # [Processing Signal] ONLY send on User Input Turn Complete (not Model Turn Complete)
                            if (server_content.turn_complete and server_content.input_transcription):
                                processing_msg = WebSocketMessage(
                                    mime_type="application/json",
                                    role="status",
                                    data="processing"
                                )
                                await ChatServiceClinic.safe_send_text(websocket, processing_msg.json(), user_id)
                                
                            if server_content.turn_complete or server_content.interrupted:
                                suppress_next_audio = False
                                if retry_state:
                                    retry_state.force_suppress_audio = False
                        
                        # 4. Handle Tool Calls
                        if event.tool_call:
                             # [Processing Signal] Send 'processing' immediately on tool call (User finished input)
                             processing_msg = WebSocketMessage(
                                    mime_type="application/json",
                                    role="status",
                                    data="processing"
                                )
                             await ChatServiceClinic.safe_send_text(websocket, processing_msg.json(), user_id)

                             tool_info = await ChatServiceClinic._process_tool_calls(
                                event, user_id, websocket, session, cache_handler, tool_service, language,  tool_info, retry_state
                            )
                             
                             # Check for booking confirmation to trigger suppression
                             for call in tool_info.tool_function_call:
                                 if call.name == 'show_booking_confirmation':
                                     logger.info(f"Booking Confirmation Detected. Suppressing subsequent AI Audio for {user_id}")
                                     suppress_next_audio = True
            
                except ConnectionClosed:
                    logger.warning(f"[Gemini] Websocket closed unexpectedly for user {user_id}. Triggering reconnect.")
                    raise 

        except ConnectionClosed:
            raise
        except Exception as e:
            logger.error(f"[Agent Loop Crash]: {e}", exc_info=True)
            raise e

    # --- Sub-Modules for Agent Messaging ---

    @staticmethod
    async def _handle_session_update(event, user_id: str):
        if event.session_resumption_update and event.session_resumption_update.new_handle:
            logger.info(f"[Session] Updated handle for user: {user_id}")
            await cache_handler.set_value(f"handle:{user_id}", event.session_resumption_update.new_handle, ttl=3600)

    @staticmethod
    async def _handle_usage_and_stats(event, server_content, user_id: str, websocket, session_totals: SessionTotals,current_text: str, current_text_transcribed: str, tool_info: ToolInfo) -> int:
        """Calculates cost, logs stats, and sends usage metadata to client."""
        if server_content.turn_complete or server_content.interrupted:
            usage = event.usage_metadata
            if usage:
                raw_prompt = getattr(usage, 'prompt_tokens_details', None) or []
                prompt_details = [{"modality": d.modality, "tokenCount": d.token_count or 0} for d in raw_prompt]
                raw_response = getattr(usage, 'response_tokens_details', None) or []
                response_details = [{"modality": d.modality, "tokenCount": d.token_count or 0} for d in raw_response]

                turn_cost = calculate_turn_cost(prompt_details, response_details)
                
                session_totals.total_prompt_tokens += (usage.prompt_token_count or 0)
                session_totals.total_response_tokens += (usage.response_token_count or 0)
                session_totals.total_tokens += (usage.total_token_count or 0)
                session_totals.total_cost_inr += turn_cost

                logger.info(f"₹ [USAGE] {user_id}: Cost=₹{turn_cost:.4f} | Total=₹{session_totals.total_cost_inr:.4f}")

                # Log to session history
                from domain.models import TurnStats, UsageMetadata, TokenDetail
                turn_stats_obj = TurnStats(
                    prompt=usage.prompt_token_count or 0,
                    response=usage.response_token_count or 0,
                    total=usage.total_token_count or 0,
                    cost_inr=turn_cost,
                    promptTokensDetails=prompt_details,
                    responseTokensDetails=response_details,
                )
                
                
                usage_metadata = UsageMetadata(
                    turn_status=turn_stats_obj,
                    session_cumulative=session_totals.copy()
                )
                
                has_spoken_tokens = (usage.response_token_count or 0) > 0
                
                # Check if AI actually spoke
                if has_spoken_tokens:
                    if current_text_transcribed != "":
                        asyncio.create_task(SessionRepository.log_event(session_id=user_id, event_type="user_message", content=current_text_transcribed,tool_details = {}))
                    
                    asyncio.create_task(SessionRepository.log_event(
                        session_id=user_id,
                        event_type="model_message", 
                        content=current_text,
                        tool_details = {},
                        metadata= usage_metadata
                    ))
                    
                    current_text = ""
                    current_text_transcribed = ""
                    
                    msg = WebSocketMessage(
                        mime_type="Completed", 
                        role="finish", 
                        data="AI Completed Speaking", 
                    )
                    await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)

                # Check if tools were used
                if (tool_info.tool_used != []):
                    asyncio.create_task(SessionRepository.log_event(
                        session_id=user_id,
                        event_type="tool", 
                        content="",
                        tool_details = tool_info,
                        metadata= usage_metadata
                    ))

                    msg = WebSocketMessage(
                        mime_type="Completed", 
                        role="finish", 
                        data="AI Completed Displaying Tool", 
                    )
                    await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)
                    
                # Check for no response case
                if not has_spoken_tokens and tool_info.tool_used == []:
                    asyncio.create_task(SessionRepository.log_event(
                        session_id=user_id,
                        event_type="No Response", 
                        content="No response from AI, Only Input token was sent",
                        tool_details = tool_info,
                        metadata= usage_metadata
                    ))
                    
                tool_info = ToolInfo() # RESET HERE FOR ALL CASES
                     
                message = WebSocketMessage(
                     mime_type="application/json", 
                     data="", 
                     turn_complete=server_content.turn_complete,
                     interrupted=server_content.interrupted,
                     usageMetadata=usage_metadata
                )
                        
                # Frontend expects flat JSON for usage currently.
                from domain.models import UsagePayload
                
                payload_obj = UsagePayload(
                    turn_complete=server_content.turn_complete,
                    interrupted=server_content.interrupted,
                    usageMetadata=usage_metadata
                )
                
                await ChatServiceClinic.safe_send_text(websocket, payload_obj.json(), user_id)
                return 1, current_text, current_text_transcribed, tool_info, session_totals
        return 0, current_text, current_text_transcribed, tool_info, session_totals

    @staticmethod
    async def _handle_server_content(server_content, user_id: str, websocket, retry_state: RetryState, current_text: str, current_text_transcribed: str, usage_flag: int, suppress_audio: bool = False) -> str:
        """Handles model audio, text output, and transcription."""
        
        # Audio Output
        if server_content.model_turn:
            for part in server_content.model_turn.parts:
                if part.inline_data and part.inline_data.mime_type.startswith("audio/"):
                    if suppress_audio:
                        logger.info(f"[Audio Filter] Suppressed AI Audio chunk (Length: {len(part.inline_data.data)}) for {user_id}.")
                        continue
                        
                    b64_data = base64.b64encode(part.inline_data.data).decode("ascii")
                    # logger.debug(f"[Audio Stream] Sending chunk {len(b64_data)} bytes to {user_id}")
                    msg = WebSocketMessage(mime_type=part.inline_data.mime_type, data=b64_data)
                    await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)
        
        # Text Output (Transcript of model audio)
        if server_content.output_transcription:
        
            if server_content.output_transcription.finished:
                '''msg = WebSocketMessage(
                        mime_type="Completed", 
                        role="finish", 
                        data="AI Completed Speaking", 
                    )
                await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)'''
            text_content = server_content.output_transcription.text
            if text_content is None:
                return current_text, current_text_transcribed
            
            logger.info(f"[AI Text]: {text_content}, {current_text}")
            current_text += text_content

            '''if server_content.turn_complete: # Log aggregated text
                 asyncio.create_task(SessionRepository.log_event(session_id=user_id, event_type="model_message", content=current_text, metadata=None))
                 current_text = "" # Reset buffer'''

            if retry_state and server_content.turn_complete:
                retry_state.last_msg = None

            msg = WebSocketMessage(
                mime_type="text/plain", 
                role="model", 
                data=text_content, 
                turn_complete=server_content.turn_complete
            )
            await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)

        # User Input Transcription
        if server_content.input_transcription:
            logger.info(f"[User Transcribed]: {server_content.input_transcription.text},{current_text_transcribed}")
            text_content_transcribed = server_content.input_transcription.text
            if server_content.input_transcription.text is None:
                return current_text, current_text_transcribed
                
            current_text_transcribed += text_content_transcribed
            print(f"User Turn Status:{server_content.turn_complete}")
            '''if server_content.turn_complete: # Log aggregated text
                 asyncio.create_task(SessionRepository.log_event(session_id=user_id, event_type="user_message", content=current_text_transcribed, metadata=None))
                 current_text_transcribed = "" # Reset buffer'''
                 
            msg = WebSocketMessage(
                mime_type="text/plain", 
                role="user", 
                data=server_content.input_transcription.text, 
                turn_complete=server_content.turn_complete
            )
            await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)
            
            if server_content.turn_complete:
                processing_msg = WebSocketMessage(
                    mime_type="application/json",
                    role="status",
                    data="processing"
                )
                await ChatServiceClinic.safe_send_text(websocket, processing_msg.json(), user_id)

        return current_text, current_text_transcribed

    @staticmethod
    async def _process_tool_calls(event, user_id: str, websocket, session, cache_handler, tool_service, language: str, tool_info: ToolInfo, retry_state: RetryState = None):
        """Orchestrates retrieval, execution, UI updates, and response sending for tools."""
        responses = []
        
        for tool_call in event.tool_call.function_calls:
            print(tool_call)
            tool_name = tool_call.name
            tool_id = tool_call.id
            args = tool_call.args
            
            tool_info.tool_used.append(ToolUsed(tool_name=tool_name, tool_id=tool_id, arguments=args))
            logger.info(f"[Gemini Tool Request] Name: {tool_name} | ID: {tool_id} | Args: {args}")
            
            # 1. Execute Logic (Returns Pydantic Model now)
            session_data = SessionRepository.ACTIVE_SESSIONS.get(user_id)
            current_clinic_id = session_data.clinic_id if session_data else None
            bot_mode = session_data.bot_mode if session_data else "clinic"
            
            result_tool = await tool_service.execute_tool(tool_name, args, cache_handler, clinic_id=current_clinic_id)
            logger.info(f"[Tool Result] {tool_name}: {result_tool}")
            
            # Serialize for logging
            result_dict = result_tool.dict() if hasattr(result_tool, 'dict') else result_tool
            
            tool_info.tool_function_call.append(ToolFunctionCall(name=tool_name, tool_output=result_dict))


            # 3. Dispatch UI Update
            should_dispatch = True
            play_audio_flag = True
            
            if tool_name == 'show_booking_confirmation' and retry_state and retry_state.booking_confirmed:
                logger.info(f"[Tool Handler] Manual trigger handled audio, but dispatching UI update for data integrity.")
                # We do NOT skip dispatch, so UI gets the IDs.
                # But we suppress the audio in the UI method.
                play_audio_flag = False
                
                # Reset flag
                retry_state.booking_confirmed = False 

            final_result = None
            if should_dispatch:
                final_result = await ChatServiceClinic._dispatch_tool_ui_response(
                    tool_name, tool_id, args, result_tool, websocket, user_id, language, play_audio=play_audio_flag
                )
            
             # Reset complete message since it's already sent manually or suppression is key
             # Actually, simpler: if we skipped dispatch, we still need to send tool response to Gemini.
             
            msg = WebSocketMessage(
                mime_type="Completed", 
                role="finish", 
                data="AI Completed Displaying Tool", 
            )
            await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)
            
            # Serialize final result for Gemini response if it's a model
            if final_result:
                response_content = final_result.dict() if hasattr(final_result, 'dict') else final_result
            else:
                response_content = result_dict

            tool_info.tool_result.append(ToolResult(tool_name=tool_name, tool_id=tool_id, output=response_content))
            
            responses.append(types.FunctionResponse(id=tool_id, name=tool_name, response=response_content))

        if responses:
            await asyncio.sleep(1.0) 
            await session.send_tool_response(function_responses=responses)
            
        return tool_info

    @staticmethod
    async def _dispatch_tool_ui_response(tool_name: str, tool_id: str, args: dict, result_tool, websocket, user_id: str, language: str, play_audio: bool = True):
        """Routes tool results to specific UI handling methods."""
        
        if isinstance(result_tool, ToolErrorResponse):
             return result_tool

        if tool_name == 'get_doctor_carousel_data':
            if isinstance(result_tool, DoctorCarouselResponse):
                return await ChatServiceClinic._send_doctor_grid_ui(tool_id, result_tool, websocket, user_id)

        elif tool_name == 'validate_appointment_date_and_time':
            return result_tool 

        elif tool_name == 'get_consultation_types':
            if isinstance(result_tool, ConsultationTypesResponse):
                return await ChatServiceClinic._send_consultation_options_ui(tool_name, tool_id, result_tool, websocket, user_id)
        
        elif tool_name == 'get_meeting_types':
            if isinstance(result_tool, MeetingTypesResponse):
                return await ChatServiceClinic._send_consultation_options_ui(tool_name, tool_id, result_tool, websocket, user_id)

        elif tool_name == 'get_clinics':
             if isinstance(result_tool, ClinicOptionsResponse):
                # Use dedicated UI type for clinic selection
                return await ChatServiceClinic._send_clinic_options_ui(tool_name, tool_id, result_tool, websocket, user_id)

        elif tool_name == 'show_booking_confirmation':
            if isinstance(result_tool, BookingConfirmationResponse):
                return await ChatServiceClinic._send_booking_confirmation_ui(tool_id, result_tool, websocket, user_id, language, play_audio=play_audio)

        elif tool_name == 'find_available_slots':
            if isinstance(result_tool, SlotResponse):
                return await ChatServiceClinic._send_slot_cards_ui(tool_id, args, result_tool, websocket, user_id)
            
        return None

    # --- UI Component Senders ---

    @staticmethod
    async def _send_doctor_grid_ui(tool_id: str, result_tool: DoctorCarouselResponse, websocket, user_id: str) -> dict:
        transformed_doctors = []
        for doc in result_tool.doctors:
            # Create DoctorUIModel
            ui_model = DoctorUIModel(
                doctor_name=getattr(doc, 'doctor_name', None) or doc.name,
                Doctor_Speciality=doc.speciality,
                Availability=doc.availability,
                doctor_photo=doc.profile_image,
                doctor_link=doc.doctor_link,
                doctor_id=doc.doctor_id,
                Experience=doc.experience
            )
            transformed_doctors.append(ui_model.dict(exclude_none=True))
        
        msg = WebSocketMessage(
            mime_type="application/json",
            role="ui",
            data={ "name": "get_doctor_carousel_data", "id": tool_id, "type": "doctor_grid", "doctors": transformed_doctors, "mic": "off" }
        )
        await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)
        
        return {"status": "Doctors displayed. Do not speak."}

    @staticmethod
    async def _send_consultation_options_ui(tool_name: str, tool_id: str, result_tool, websocket, user_id: str) -> dict:
        options = []
        if isinstance(result_tool, ConsultationTypesResponse):
            consultation_objects = result_tool.consultations
            options = [item.get("consultation_name") for item in consultation_objects if item.get("consultation_name")]
        elif isinstance(result_tool, MeetingTypesResponse):
            options = result_tool.consultations
        elif isinstance(result_tool, ClinicOptionsResponse):
            options = [c.clinic_name for c in result_tool.clinics]

        if len(options) == 1:
            logger.info(f"Single option found ({options[0]}). Suppressing UI card to allow auto-selection.")
            result_dict = result_tool.dict()
            result_dict['info'] = f"Only one option '{options[0]}' available. I have automatically selected it. Please proceed to the next step."
            return result_dict

        msg = WebSocketMessage(
            mime_type="application/json",
            role="ui",
            data={ "name": tool_name, "id": tool_id, "type":"consultation_options", "options": options, "mic": "off" }
        )
        await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)
        
        return result_tool 

    @staticmethod
    async def _send_clinic_options_ui(tool_name: str, tool_id: str, result_tool: ClinicOptionsResponse, websocket, user_id: str) -> dict:
        options = [c.clinic_name for c in result_tool.clinics]

        if len(options) == 1:
            logger.info(f"Single clinic found ({options[0]}). Suppressing UI card to allow auto-selection.")
            result_dict = result_tool.dict()
            result_dict['info'] = f"Only one clinic '{options[0]}' available. I have automatically selected it. Please proceed to the next step."
            return result_dict

        msg = WebSocketMessage(
            mime_type="application/json",
            role="ui",
            data={ "name": tool_name, "id": tool_id, "type":"clinic_options", "options": options, "mic": "off" }
        )
        await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)
        
        return result_tool

    @staticmethod
    async def _send_booking_confirmation_ui(tool_id: str, result_tool: BookingConfirmationResponse, websocket, user_id: str, language: str, play_audio: bool = True):
        # Mappings from ShowBookingConfirmationArgs (snake_case) to UI Model (camelCase)
        summary = result_tool.summary
        details = BookingConfirmationUIModel(
            doctorName=summary.doctor_name,
            doctorId=summary.doctor_id,
            clinicName=summary.clinic_name,
            time=summary.selected_time,
            date=summary.selected_date,
            consultationObject=summary.selected_consultation_object
        )
        
        msg = WebSocketMessage(
             mime_type="application/json",
             role="ui",
             data={ "name": "show_booking_confirmation", "id": tool_id, "type":"booking_confirmation", "details": details.dict(), "mic": "off" }
        )
        await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)

        if play_audio:
            # 1. Try S3 URL first
            s3_url = await AudioService.get_s3_audio_url("confirmation", language)
            if s3_url:
                audio_msg = WebSocketMessage(
                    mime_type="audio/url",
                    data=s3_url,
                    intent="confirmation",
                    language=language
                )
                await ChatServiceClinic.safe_send_text(websocket, audio_msg.json(), user_id)
            else:
                logger.warning(f"No confirmation audio found (S3 S3_URL_ONLY). Playing silence.")
        else:
            logger.info(f"Skipping static confirmation audio for {user_id} (already played).")
        
        return {"status": "Booking confirmed. Static audio played to user. DO NOT SPEAK."}

    @staticmethod
    async def _send_slot_cards_ui(tool_id: str, args: dict, result_tool: SlotResponse, websocket, user_id: str):
        if result_tool.suggested_slots:
            slots_list = result_tool.suggested_slots
            clinic_name = result_tool.clinic_name
            distance = result_tool.distance
            
            # Priority: API returned date -> Requested date
            actual_date = result_tool.date if result_tool.date else args.get('appointment_date')
            
            # Extract metadata
            cons_details = result_tool.consultation_details or {}
            cons_id = cons_details.get("consultation_id")
            proc_dur = cons_details.get("procedure_duration")
            # Fallback for name
            cons_name = cons_details.get("consultation_name") or args.get('consultation_type')
            
            slot_objects = []
            cost_options = ["800","900","700"]
            for slot_time in slots_list:
                card = SlotCard(
                    doctor_name=args.get('doctor_name'),
                    doctor_id=args.get('doctor_id'),
                    clinic_name=clinic_name,
                    clinic_id=result_tool.clinic_id,
                    clinic_target_id=result_tool.clinic_target_id or cons_details.get("clinic_target_id") or cons_details.get("clinicTargetId"),
                    distance_km=distance,
                    best_available_slot=slot_time,
                    cost=random.choice(cost_options),
                    date=actual_date, # Use Actual Date
                    consultation_id=str(cons_id) if cons_id else None,
                    procedure_duration=int(proc_dur) if proc_dur else None,
                    consultation_name=cons_name
                )
                slot_objects.append(card.dict(exclude_none=True))
            
            msg = WebSocketMessage(
                mime_type="application/json",
                role="ui",
                data={ "name": "display_time_slots", "id": tool_id, "type": "slot_cards", "slots": slot_objects, "mic": "off" }
            )
            await ChatServiceClinic.safe_send_text(websocket, msg.json(), user_id)
            
            return {
                "status": "slots_displayed", 
                "suggested_slots": slots_list, 
                "date": actual_date, 
                "date_changed": result_tool.date_changed, 
                "message": result_tool.message
            }
            
        return result_tool

    @staticmethod
    async def client_to_agent_loop(websocket, session, user_id, tool_service, language: str = "English", retry_state: RetryState = None):
        """Handles incoming WebSocket stream (Audio/Text)."""
        
        try:
            if retry_state is None:
                 retry_state = RetryState() # Should be passed from caller, but safety check

            # --- AUTO-TRIGGER HELLO ONLY FOR NEW SESSIONS ---
            if retry_state.first_run:
                logger.info(f"[Auto Trigger] first_run is TRUE. Triggering greeting for {user_id}")
                retry_state.first_run = False 
                
                # 1. Try S3 URL first for initial greeting
                s3_url = await AudioService.get_s3_audio_url("booking", language)
                if s3_url:
                    logger.info(f"[Auto Trigger] Sending Static Greeting Audio URL: {s3_url}")
                    audio_msg = WebSocketMessage(
                        mime_type="audio/url",
                        data=s3_url,
                        intent="booking",
                        language=language
                    )
                    await ChatServiceClinic.safe_send_text(websocket, audio_msg.json(), user_id)
                
                logger.info(f"[Auto Trigger] Sending Text 'Hello' to Gemini for user: {user_id}")
                # Send text to model to trigger response. 
                # Note: System prompt already instructs Gemini to be brief if it's a greeting.
                await session.send_client_content(
                    turns=[{"role": "user", "parts": [{"text": "Hello, Please Greet the User"}]}],
                    turn_complete=True
                )
                 
                asyncio.create_task(SessionRepository.log_event(session_id=user_id, event_type="user_message", content="Hello (auto-trigger)",tool_details = {}))

            while True:
                text_data = await websocket.receive_text()
                msg = json.loads(text_data)
                
                # Update retry state
                retry_state.last_msg = msg

                if msg.get("mime_type", "").startswith("audio/"):
                    logger.info("[Client Loop] Received Audio Chunk")
                    await session.send_realtime_input(
                        audio=types.Blob(data=base64.b64decode(msg["data"]), mime_type=msg["mime_type"])
                    )
                elif msg.get("mime_type") == "text/plain":
                    logger.info(f"[Client Loop] Received Text: {msg['data']}")
                    
                    user_text_lower = msg['data'].strip().lower()
                    if user_text_lower not in ["hi", "hello"]:
                        await session.send_client_content(
                            turns=[{"role": "user", "parts": [{"text": msg['data']}]}], 
                            turn_complete=True
                        )
                        
                        asyncio.create_task(SessionRepository.log_event(session_id=user_id, event_type="user_message", content=msg['data'],tool_details = {}))
                    else:
                        logger.info("[Client Loop] Ignored 'hi' text to avoid interrupting greeting.")
                elif msg["mime_type"] == "application/json":
                    tool_data = msg.get('data', {})
                    
                    # --- MANUAL BOOKING TRIGGER ---
                    if tool_data.get("name") == "force_booking_confirmation":
                        logger.info(f"[Force Trigger] Manual Booking Confirmation for {user_id}")
                        # Suppress AI audio for this turn since we are handling it statically
                        if retry_state:
                            # retry_state.force_suppress_audio = True # REMOVED: Causes stuck suppression
                            retry_state.booking_confirmed = True
                            
                        slot_data = tool_data.get("slot", {})
                        
                        from domain.models import BookingConfirmationResponse, ShowBookingConfirmationArgs
                        
                        # Ensure IDs are passed if available in slot_data
                        # Assuming slot_data comes from specific SlotCard which now has IDs
                        clinic_target_id = slot_data.get('clinic_target_id')
                        clinic_id_val = slot_data.get('clinic_id')
                        
                        # Extract Metadata propagated via SlotCard
                        cons_id = slot_data.get('consultation_id')
                        proc_dur = slot_data.get('procedure_duration')
                        cons_name = slot_data.get('consultation_name') # Prioritize specific name

                        mock_summary = ShowBookingConfirmationArgs(
                            doctor_name=slot_data.get('doctor_name'),
                            doctor_id=slot_data.get('doctor_id', 'unknown'),
                            clinic_name=slot_data.get('clinic_name'),
                            selected_time=slot_data.get('best_available_slot'),
                            selected_date=slot_data.get('date'),
                            selected_consultation_object={
                                "clinic_target_id": clinic_target_id,
                                "clinic_id": clinic_id_val,
                                "consultation_name": cons_name or "Consultation", # Minimal default if missing
                                "clinic_name": slot_data.get('clinic_name'),
                                "consultation_id": cons_id,
                                "procedure_duration": int(proc_dur) if proc_dur else None,
                                "procedureDuration": int(proc_dur) if proc_dur else None # camelCase backup
                            } 
                        )
                        
                        mock_response = BookingConfirmationResponse(summary=mock_summary, status="confirmed_manually")
                        await ChatServiceClinic._send_booking_confirmation_ui("manual_trigger", mock_response, websocket, user_id, language, play_audio=True)
                        continue # Skip standard tool processing

                    # --- STANDARD TOOL RESPONSE ---
                    tool_name = tool_data['name']
                    tool_id = tool_data['id']
                    if 'response' in tool_data:
                        result = tool_data['response']
                    else:
                        result = {"error": tool_data.get('error', 'Unknown error from client.')}
                    logger.info(f"[UI Tool Response] {tool_name}: {result}")
                    asyncio.create_task(SessionRepository.log_event(
                          session_id=user_id, event_type="tool_result_ui", content=tool_name, metadata={"tool_id": tool_id, "output": result}
                    ))
                    
                    response = types.FunctionResponse(id=tool_id, name=tool_name, response=result)
                    await session.send_tool_response(function_responses=[response])
                    
        except WebSocketDisconnect:
            logger.info("WebSocket Client disconnected gracefully.")
            raise 
        except Exception as e:
            logger.error(f"[Client Loop Error] {user_id}: {e}", exc_info=True)
            raise

    @staticmethod
    async def form_assistant_client_to_agent(websocket, session):
        """
        Handles incoming messages from the Form Assistant Client (Audio/Text input).
        Forwards them to the Gemini Session.
        """
        try:
            while True:
                data = await websocket.receive_text()
                msg = json.loads(data)
                
                if msg.get("mime_type", "").startswith("audio/"):
                    # Send audio to Gemini
                    raw_data = base64.b64decode(msg["data"])
                    logger.info(f"[(Form) Client Loop] Received Audio Chunk: {len(raw_data)} bytes")
                    await session.send_realtime_input(
                        audio=types.Blob(data=raw_data, mime_type=msg["mime_type"])
                    )
                elif msg.get("mime_type") == "text/plain":
                        # Send text input to Gemini
                        await session.send_client_content(
                        turns=[{"role": "user", "parts": [{"text": msg["data"]}]}], 
                        turn_complete=True
                    )
        except WebSocketDisconnect:
            logger.info("(Form) Client disconnected.")
            raise 
        except Exception as e:
            logger.error(f"(Form) Client Loop Error: {e}")
            raise

    @staticmethod
    async def form_assistant_agent_to_client(websocket, session):
        """
        Handles events from Gemini (Tool Calls, Server Content).
        Sends Extraction JSON to Client.
        Maintains 'Silent Mode' (no audio/text output to client).
        """
        required_fields = {"name", "dob", "gender"}
        try:
            while True: 
                async for event in session.receive():
                    # Handle Tool Call
                    if event.tool_call:
                        logger.info(f"[(Form) Agent Loop] Tool Call: {event.tool_call}")
                        for fc in event.tool_call.function_calls:
                            if fc.name == "update_patient_form":
                                args = fc.args
                                logger.info(f"[(Form) Agent Loop] Extracted: {args}")
                                
                                # Send Extraction to Client
                                await websocket.send_json({
                                    "type": "extraction",
                                    "data": args
                                })
                                
                                # Calculate missing fields for Tool Response
                                provided = set(args.keys())
                                missing = required_fields - provided
                                
                                tool_output = {
                                    "result": "success",
                                    "captured": list(provided),
                                    "missing": list(missing),
                                    "next_step": "LISTEN_FOR_MORE" if missing else "CONFIRM_COMPLETION"
                                }
                                logger.info(f"[(Form) Agent Loop] Tool Output: {tool_output}")

                                # Send Tool Response to acknowledge
                                try:
                                    await session.send_tool_response(
                                        function_responses=[
                                            {
                                                "name": fc.name,
                                                "id": fc.id,
                                                "response": tool_output
                                            }
                                        ]
                                    )
                                except Exception as e:
                                    logger.warning(f"Failed to send tool response: {e}")

                    # Handle Server Content (Logging Only - Silent Mode)
                    server_content = event.server_content
                    if server_content:
                        # Log Transcription
                        if hasattr(server_content, 'input_transcription') and server_content.input_transcription:
                            tr = server_content.input_transcription
                            if tr.text:
                                logger.info(f"[(Form) User Transcribed]: {tr.text}")

                        # Log Model Response (but do NOT send to client)
                        if server_content.model_turn:
                            for part in server_content.model_turn.parts:
                                text = part.text
                                if text:
                                    logger.info(f"[(Form) Gemini Spoke (Silent)]: {text}")
                
                logger.info("(Form) Gemini receive loop ended normally.")
                # break # Optional, depending on if you want it to restart

        except Exception as e:
            logger.error(f"(Form) Agent Loop Error: {e}")
            raise


