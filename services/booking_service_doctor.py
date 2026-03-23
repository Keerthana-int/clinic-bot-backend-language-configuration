import re
import httpx
from datetime import datetime
from infrastructure.logger import logger
from infrastructure.config import Config
import asyncio
from repositories.session_repo import SessionRepository
from domain.models import ToolInfo, ToolUsed, ToolFunctionCall

class BookingServiceDoctor:
    @staticmethod
    async def book_appointment(
        doctor_id: str, selected_date: str, selected_time: str,
        selected_consultation_object: dict, patient_form_data: dict, user_id: str,
        clinic_id: str = None, 
        clinic_target_id: str = None, 
        clinic_name: str = None, 
        clinic_phone_number: str = None
    ) -> dict:
        """Booking call optimized for Doctor Bot mode."""
        MAX_ATTEMPTS = Config.BOOKING_MAX_ATTEMPTS
        patient_name = patient_form_data.get('name', 'Unknown')
        logger.info(f"[SERVICE-DOCTOR] book_appointment | Patient: {patient_name} | Slot: {selected_time} {selected_date}")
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

            d_name = None
            # Robust helper for consultation object values
            def get_val(obj, snake, camel):
                return obj.get(snake) or obj.get(camel)

            # Resolve Clinic Target ID
            cons_target_id = get_val(selected_consultation_object, "clinic_target_id", "clinicTargetId")
            if cons_target_id:
                try:
                    final_target_id = int(str(cons_target_id))
                except:
                    final_target_id = int(Config.DEFAULT_CLINIC_TARGET_ID or 0)
            else:
                 logger.warning(f"Clinic Target ID missing in consultation object! Fallback to Config: {Config.DEFAULT_CLINIC_TARGET_ID}")
                 final_target_id = int(Config.DEFAULT_CLINIC_TARGET_ID or 0)

            # Resolve Clinic Name
            cons_clinic_name = get_val(selected_consultation_object, "clinic_name", "clinicName")
            final_clinic_name = cons_clinic_name if cons_clinic_name else (clinic_name or "")

            # Resolve Clinic ID (Numeric)
            final_clinic_id_int = 0
            # 1. Try from argument
            target_clinic_source = clinic_id if clinic_id else Config.CLINIC_ID
            try:
                if target_clinic_source and "_" in target_clinic_source:
                    final_clinic_id_int = int(target_clinic_source.split('_')[1])
                elif target_clinic_source:
                    final_clinic_id_int = int(target_clinic_source)
            except:
                pass
            
            # 2. Try from consultation object
            if final_clinic_id_int == 0:
                c_id_alt = get_val(selected_consultation_object, "clinic_id", "clinicId")
                if c_id_alt:
                    try:
                        final_clinic_id_int = int(str(c_id_alt).replace("CID_","").replace("_",""))
                    except:
                        pass

            # 3. DOCTOR BOT SPECIAL: Resolve clinic from Doctor Details if ID still 0
            if final_clinic_id_int == 0 and doc_user_id:
                try:
                    logger.info(f"[Doctor Bot] Resolving Clinic ID from Doctor Details for {doctor_id}")
                    doctor_url = f"{Config.API_BASE_URL}{Config.API_BASE_PATH}/doctor/details/{doctor_id}"
                    async with httpx.AsyncClient(timeout=5.0) as client:
                        d_resp = await client.get(doctor_url, headers=Config.get_headers())
                        if d_resp.status_code == 200:
                            d_json = d_resp.json()
                            d_data = d_json.get("data", {})
                            d_clinics = d_data.get("clinics", [])
                            # Capture name here
                            if not d_name:
                                d_name = d_data.get("name") or d_data.get("doctor_name")
                            
                            matched_clinic = None
                            
                            # Match by Target ID
                            if final_target_id:
                                matched_clinic = next((c for c in d_clinics if str(c.get("clinic_target_id") or c.get("clinicTargetId") or "") == final_target_id), None)
                            
                            # Match by Name
                            if not matched_clinic and final_clinic_name:
                                matched_clinic = next((c for c in d_clinics if (c.get("clinic_name") or c.get("clinicName") or "").lower().strip() == final_clinic_name.lower().strip()), None)
                            
                            if matched_clinic:
                                found_cid = matched_clinic.get("clinic_id") or matched_clinic.get("clinicId")
                                if found_cid:
                                    final_clinic_id_int = int(found_cid)
                                    # Update clinic name from resolved clinic if available and current is generic/empty
                                    resolved_name = matched_clinic.get("clinic_name") or matched_clinic.get("clinicName")
                                    if resolved_name and (not final_clinic_name or "select" in final_clinic_name.lower()):
                                        final_clinic_name = resolved_name
                                    logger.info(f"Resolved clinic_id: {final_clinic_id_int}, name: {final_clinic_name}")
                except Exception as e:
                    logger.error(f"Failed to resolve clinic via doctor details: {e}")

            # 3.5. Resolve Clinic Phone Number if missing
            if (not clinic_phone_number or clinic_phone_number == Config.DEFAULT_CLINIC_PHONE_NUMBER) and final_clinic_id_int:
                try:
                    from services.tool_service_clinic import ToolServiceClinic
                    details = await ToolServiceClinic.get_clinic_details(str(final_clinic_id_int))
                    if details:
                         if details.get("phone"):
                            clinic_phone_number = details.get("phone")
                         if details.get("name") and (not final_clinic_name or "select" in final_clinic_name.lower()):
                             final_clinic_name = details.get("name")
                except Exception as e:
                    logger.warning(f"[Doctor Bot] Failed to fetch clinic phone number: {e}")

            # Resolve Doctor Name for Payload
            if not d_name:
                d_name = selected_consultation_object.get("doctor_name") or selected_consultation_object.get("doctorName")
            
            # Fallback 1: Session Metadata
            if not d_name and user_id:
                try:
                    from repositories.session_repo import SessionRepository
                    # Fix: use get_session_data instead of non-existent get_session_metadata
                    meta = await SessionRepository.get_session_data(user_id)
                    if meta and meta.get("doctor_name"):
                        d_name = meta.get("doctor_name")
                        logger.info(f"[SERVICE-DOCTOR] Resolved doctor name from session data: {d_name}")
                except Exception as e:
                    logger.warning(f"[SERVICE-DOCTOR] Session data lookup failed: {e}")

            if not d_name and doctor_id:
                try:
                    from infrastructure.database import cache_handler
                    doc_details = await cache_handler.get_value(f"doctor:{doctor_id}:details")
                    if doc_details:
                         d_name = doc_details.get("name") or doc_details.get("doctor_name")
                    else:
                        if "_" in str(doctor_id):
                            parts = str(doctor_id).split("_")
                            short_id = parts[-1]
                            if short_id:
                                doc_details = await cache_handler.get_value(f"doctor:{short_id}:details")
                                if doc_details:
                                    d_name = doc_details.get("name") or doc_details.get("doctor_name")
                except Exception as e:
                    logger.warning(f"[SERVICE-DOCTOR] Failed to lookup doctor name in cache: {e}")
            
            # Last Resort: If still missing, try a direct API call if not already done
            if not d_name and (doctor_id or (locals().get('doc_user_id'))):
                try:
                    target_id_for_api = locals().get('doc_user_id') or doctor_id
                    # Ensure it's not a generic ID
                    if target_id_for_api:
                        logger.info(f"[Doctor Bot] Final attempt to resolve doctor name via API for {target_id_for_api}")
                        doctor_url = f"{Config.API_BASE_URL}{Config.API_BASE_PATH}/doctor/details/{target_id_for_api}"
                        async with httpx.AsyncClient(timeout=5.0) as client:
                            d_resp = await client.get(doctor_url, headers=Config.get_headers())
                            if d_resp.status_code == 200:
                                d_data = d_resp.json().get("data", {})
                                d_name = d_data.get("name") or d_data.get("doctor_name")
                                if d_name:
                                    logger.info(f"[Doctor Bot] Resolved doctor name via final API call: {d_name}")
                except Exception as e:
                    logger.warning(f"[SERVICE-DOCTOR] Final API lookup failed: {e}")

            # Final payload construction
            from domain.models import ExternalBookingPayload
            
            # 4. Slot Duration (Mapped to procedure_duration per logical flow)
            slot_duration_val = get_val(selected_consultation_object, "procedure_duration", "procedureDuration")
            # Ensure it's an int
            try:
                final_slot_duration = int(slot_duration_val) if slot_duration_val else None
            except:
                final_slot_duration = None

            # 5. Procedures Target ID (Consultation ID)
            procedures_target_id_val = get_val(selected_consultation_object, "consultation_id", "consultationId")
            final_procedures_target_id = str(procedures_target_id_val) if procedures_target_id_val else None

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
                procedures_target_id=final_procedures_target_id,
                patient_queue_status=str(Config.PATIENT_QUEUE_STATUS_SCHEDULED),
                consultation_type=get_val(selected_consultation_object, "consultation_type", "consultationType") or "in-person",
                doctor_name=d_name
            )
            payload = payload_obj.dict()
            logger.info(f"[PAYLOAD DEBUG]: {payload}")
            tool_info.tool_used.append(ToolUsed(tool_name="Book_Appointment", tool_id=None, arguments=payload))
            
        except Exception as e:
            logger.error(f"[SERVICE-DOCTOR ERROR] Payload creation failed: {e}", exc_info=True)
            return {"error": str(e)}

        try:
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
            logger.error(f"[SERVICE-DOCTOR] Failed to update session mobile: {e}")

        # Retry Loop for External API call
        for attempt in range(MAX_ATTEMPTS):
            try:
                logger.info(f"[SERVICE-DOCTOR] Booking Attempt {attempt+1}/{MAX_ATTEMPTS}")
                logger.info(f"[SERVICE-DOCTOR] Payload: {payload}")
                async with httpx.AsyncClient() as client:
                    resp = await client.post(Config.AIMR_BOOKING_URL+"/appointment-data", json=payload, timeout=20.0)
                    data = resp.json()
                    logger.info(f"[SERVICE-DOCTOR] API Response: {data}")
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
