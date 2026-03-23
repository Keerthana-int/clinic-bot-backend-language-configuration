import re
import httpx
from datetime import datetime
from infrastructure.logger import logger
from infrastructure.config import Config
import asyncio
from repositories.session_repo import SessionRepository
from domain.models import ToolInfo, ToolUsed, ToolFunctionCall

class BookingServiceClinic:
    @staticmethod
    async def book_appointment(
        doctor_id: str, selected_date: str, selected_time: str,
        selected_consultation_object: dict, patient_form_data: dict, user_id: str,
        clinic_id: str = None, 
        clinic_target_id: str = None, 
        clinic_name: str = None, 
        clinic_phone_number: str = None
    ) -> dict:
        """Booking call optimized for Clinic Bot mode."""
        MAX_ATTEMPTS = Config.BOOKING_MAX_ATTEMPTS
        patient_name = patient_form_data.get('name', 'Unknown')
        logger.info(f"[SERVICE-CLINIC] book_appointment | Patient: {patient_name} | DocID: {doctor_id} | ClinicID: {clinic_id}")
        tool_info = ToolInfo()

        try:
            # Clean Doctor ID for external API
            if "DOC_" in doctor_id:
                doc_user_id = doctor_id.replace("DOC_", "").lstrip('0')
            elif 'D' in doctor_id:
                match = re.search(r'D(\d+)$', doctor_id)
                doc_user_id = match.group(1).lstrip('0') if match else doctor_id
            else:
                doc_user_id = doctor_id.lstrip('0')
            
            # Format Date
            try:
                d_obj = datetime.strptime(selected_date, "%Y-%m-%d")
            except ValueError:
                try:
                    d_obj = datetime.strptime(selected_date, "%d-%m-%Y")
                except ValueError:
                    return {"error": "Invalid date format"}
            
            formatted_booking_date = d_obj.strftime("%Y-%m-%d")

            # Split Name
            parts = patient_name.strip().split()
            if len(parts) > 1:
                first_name = " ".join(parts[:-1])
                last_name = parts[-1]
            else:
                first_name = patient_name
                last_name = ""
            
            # Determine Time Slot Name
            time_slot_name = "Morning"
            try:
                if selected_time and ":" in selected_time:
                    hour = int(selected_time.split(':')[0])
                    if hour >= Config.BOOKING_EVENING:
                        time_slot_name = "Evening"
                    elif hour >= Config.BOOKING_AFTERNOON:
                        time_slot_name = "After noon"
            except:
                pass

            # Robust helper for consultation object values
            def get_val(obj, snake, camel):
                return obj.get(snake) or obj.get(camel)

            # Resolve Clinic Target ID
            cons_target_id = get_val(selected_consultation_object, "clinic_target_id", "clinicTargetId")
            try:
                final_target_id = int(str(cons_target_id)) if cons_target_id else int(Config.DEFAULT_CLINIC_TARGET_ID or 0)
            except:
                final_target_id = int(Config.DEFAULT_CLINIC_TARGET_ID or 0)

            # Resolve Clinic Name
            cons_clinic_name = get_val(selected_consultation_object, "clinic_name", "clinicName")
            final_clinic_name = cons_clinic_name if cons_clinic_name else (clinic_name or "")

            # Resolve Clinic ID (Numeric) - FOR CLINIC BOT, SHOULD BE PRIORITY
            final_clinic_id_int = 0
            target_clinic_source = clinic_id if clinic_id else Config.CLINIC_ID
            try:
                if target_clinic_source and "_" in target_clinic_source:
                    final_clinic_id_int = int(target_clinic_source.split('_')[1])
                elif target_clinic_source:
                    final_clinic_id_int = int(target_clinic_source)
            except:
                pass
            
            if final_clinic_id_int == 0:
                c_id_alt = get_val(selected_consultation_object, "clinic_id", "clinicId")
                if c_id_alt:
                    try:
                        final_clinic_id_int = int(str(c_id_alt).replace("CID_","").replace("_",""))
                    except:
                        pass
            
            # Resolve Doctor Name for Payload
            d_name = selected_consultation_object.get("doctor_name") or selected_consultation_object.get("doctorName")
            
            # Fallback 1: Session Metadata
            if not d_name and user_id:
                try:
                    # Fix: use get_session_data instead of non-existent get_session_metadata
                    meta = await SessionRepository.get_session_data(user_id)
                    if meta and meta.get("doctor_name"):
                        d_name = meta.get("doctor_name")
                        logger.info(f"[SERVICE-CLINIC] Resolved doctor name from session data: {d_name}")
                except Exception as e:
                    logger.warning(f"[SERVICE-CLINIC] Session data lookup failed: {e}")

            if not d_name and doctor_id:
                try:
                    from infrastructure.database import cache_handler
                    c_id_key = clinic_id if clinic_id else Config.CLINIC_ID
                    if c_id_key:
                        if "_" in str(c_id_key): 
                            parts = str(c_id_key).split("_")
                            if len(parts) > 1: c_id_key = f"CID_{parts[1]}"
                        else:
                            c_id_key = f"CID_{c_id_key}"
                        
                        docs = await cache_handler.get_value(f"clinic:{c_id_key}:doctors")
                        if docs:
                            target_did = str(doctor_id).strip()
                            for d in docs:
                                d_id = str(d.get("doctor_id")).strip()
                                if d_id == target_did or target_did.endswith(f"_{d_id}") or d_id.endswith(f"_{target_did}") or (d_id in target_did and len(d_id) > 2):
                                    d_name = d.get("name") or d.get("doctor_name")
                                    break
                except Exception as e:
                    logger.warning(f"[SERVICE-CLINIC] Failed to lookup doctor name in cache: {e}")
            
            # Last Resort: Direct API call if still missing
            if not d_name and doctor_id:
                try:
                    import httpx
                    import re
                    # Clean Doctor ID for external API
                    target_id_for_api = doctor_id
                    if "DOC_" in str(doctor_id):
                        target_id_for_api = str(doctor_id).replace("DOC_", "").lstrip('0')
                    elif 'D' in str(doctor_id):
                        match = re.search(r'D(\d+)$', str(doctor_id))
                        target_id_for_api = match.group(1).lstrip('0') if match else str(doctor_id)
                    else:
                        target_id_for_api = str(doctor_id).lstrip('0')

                    if target_id_for_api:
                        logger.info(f"[Clinic Bot] Final attempt to resolve doctor name via API for {target_id_for_api}")
                        doctor_url = f"{Config.API_BASE_URL}{Config.API_BASE_PATH}/doctor/details/{target_id_for_api}"
                        async with httpx.AsyncClient(timeout=5.0) as client:
                            d_resp = await client.get(doctor_url, headers=Config.get_headers())
                            if d_resp.status_code == 200:
                                d_data = d_resp.json().get("data", {})
                                d_name = d_data.get("name") or d_data.get("doctor_name")
                                if d_name:
                                    logger.info(f"[Clinic Bot] Resolved doctor name via final API call: {d_name}")
                except Exception as e:
                    logger.warning(f"[SERVICE-CLINIC] Final API lookup failed: {e}")

            # Logic for Slot Duration (None default)
            slot_duration_val = get_val(selected_consultation_object, "procedure_duration", "procedureDuration")
            try:
                final_slot_duration = int(slot_duration_val) if slot_duration_val else None
            except:
                final_slot_duration = None

            # Final payload construction
            from domain.models import ExternalBookingPayload
            payload_obj = ExternalBookingPayload(
                mobile_number=patient_form_data.get("phone") or patient_form_data.get("email"),
                clinic_target_id=final_target_id, 
                clinic_id=final_clinic_id_int,
                clinic_name=final_clinic_name,
                time_slot=selected_time,
                time_slot_name=time_slot_name or "", 
                booking_date=formatted_booking_date,
                user_id=doc_user_id,
                source=Config.get_booking_source(patient_form_data.get("language", "English")), 
                first_name=first_name,
                last_name=last_name,
                dob=patient_form_data.get("dob"), 
                gender=patient_form_data.get("gender", "other").lower(), 
                address=Config.DEFAULT_ADDRESS, 
                type="booking", 
                clinic_phone_number=clinic_phone_number or Config.DEFAULT_CLINIC_PHONE_NUMBER, 
                terms=Config.DEFAULT_TERMS, 
                visit_reason=get_val(selected_consultation_object, "consultation_name", "consultationName"),
                visit_firsttime=Config.VISIT_FIRST_TIME_STATUS, 
                reminder=int(Config.DEFAULT_REMINDER_STATUS), 
                slot_duration=final_slot_duration,
                procedures_target_id=get_val(selected_consultation_object, "consultation_id", "consultationId"),
                patient_queue_status=str(Config.PATIENT_QUEUE_STATUS_SCHEDULED),
                consultation_type=get_val(selected_consultation_object, "consultation_type", "consultationType") or "in-person",
                doctor_name=d_name,
            )
            payload = payload_obj.dict()
            tool_info.tool_used.append(ToolUsed(tool_name="Book_Appointment", tool_id=None, arguments=payload))
            
        except Exception as e:
            logger.error(f"[SERVICE-CLINIC ERROR] Payload creation failed: {e}", exc_info=True)
            return {"error": str(e)}

        try:
            # Update SessionData with mobile_number, doctor_id, doctor_name
            # This ensures upload_service has the correct phone even if user_id session handle
            # Update SessionData with mobile_number, doctor_id, doctor_name, clinic_id, clinic_name
            meta_update = {
                "mobile_number": patient_form_data.get("phone") or patient_form_data.get("email"),
                "doctor_id": doctor_id,
                "clinic_name": final_clinic_name
            }
            if final_clinic_id_int:
                 meta_update["clinic_id"] = f"CID_{final_clinic_id_int}"
            if d_name:
                meta_update["doctor_name"] = d_name

            SessionRepository.update_session_metadata(session_id=user_id, **meta_update)
            
        except Exception as e:
            logger.error(f"[SERVICE-CLINIC] Failed to update session mobile: {e}")

        # Retry Loop for External API call
        for attempt in range(MAX_ATTEMPTS):
            try:
                logger.info(f"[SERVICE-CLINIC] Booking Attempt {attempt+1}/{MAX_ATTEMPTS}")
                logger.info(f"[SERVICE-CLINIC] Payload: {payload}")
                async with httpx.AsyncClient() as client:
                    resp = await client.post(Config.AIMR_BOOKING_URL+"/appointment-data", json=payload, timeout=20.0)
                    data = resp.json()
                    logger.info(f"[SERVICE-CLINIC] API Response: {data}")
                    last_usage = SessionRepository.get_last_usage_metadata(user_id)
                    
                    if data.get("status_code") in [200, 1000]:
                        tool_info.tool_function_call.append(ToolFunctionCall(name="Book_Appointment", tool_output=data))
                        asyncio.create_task(SessionRepository.log_event(user_id, "tool", "", tool_info, last_usage))
                        data["booking_payload"] = payload
                        return data
                    
                    if attempt < MAX_ATTEMPTS - 1:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    
                    tool_info.tool_function_call.append(ToolFunctionCall(name="Book_Appointment", tool_output=data))
                    asyncio.create_task(SessionRepository.log_event(user_id, "tool", "", tool_info, last_usage))
                    return data 

            except Exception as e:
                if attempt < MAX_ATTEMPTS - 1:
                    await asyncio.sleep(2 ** attempt)
                    continue
                return {"error": f"Booking failed after all attempts: {e}"}

        return {"error": "Booking failed"}
