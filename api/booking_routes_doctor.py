import asyncio
import base64
import json
import httpx
from fastapi import APIRouter
from infrastructure.logger import logger
from infrastructure.database import cache_handler
from infrastructure.config import Config
from domain.models import BookingRequest, PatientLookupRequest, SlotRequest, DoctorDetailsRequest
from services.booking_service_doctor import BookingServiceDoctor
from services.audio_service import AudioService
from services.upload_service import UploadService
from repositories.session_repo import SessionRepository
from infrastructure.websocket_manager import websocket_manager

router = APIRouter()

@router.post("/doctor/details")
async def get_doctor_details(request: DoctorDetailsRequest):
    """
    Retrieves doctor details based on doctor_id.
    """
    logger.info(f"--- DOCTOR DETAILS API CALLED for DocID: {request.doctor_id} ---")
    
    api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
    url = f"{Config.API_BASE_URL}{api_path}/doctor/details/{request.doctor_id}"

    async with httpx.AsyncClient(timeout=10.0) as client:
        for attempt in range(3):
            try:
                resp = await client.get(url, headers=Config.get_headers())
                if resp.status_code == 200:
                    data = resp.json()
                    logger.info(f"[Doctor Details] Success: {data}")
                    return data
                else:
                    logger.warning(f"[Doctor Details] Failed attempt {attempt+1}: Status {resp.status_code} - {resp.text}")
            except Exception as e:
                logger.warning(f"[Doctor Details] Error attempt {attempt+1}: {e}")
            
            if attempt < 2:
                await asyncio.sleep(1)

    return {
        "status": 500,
        "msg": "Failed to fetch doctor details from external service.",
        "data": None
    }

@router.post("/book-appointment")
async def direct_booking_endpoint(request: BookingRequest):
    """
    Booking endpoint for Doctor Bot.
    """
    logger.info(f"--- DOCTOR BOOKING API CALLED for DocID: {request.doctor_id} ---")
    
    result = await BookingServiceDoctor.book_appointment(
        doctor_id=request.doctor_id,
        selected_date=request.selected_date,
        selected_time=request.selected_time,
        selected_consultation_object=request.selected_consultation_object,
        patient_form_data=request.patient_form_data,
        user_id=request.user_id,
        clinic_id=request.clinic_id,
        clinic_target_id=request.clinic_target_id,
        clinic_name=request.clinic_name,
        clinic_phone_number=request.clinic_phone_number,
    )

    # --- SEND WEBSOCKET RESPONSE ---
    if request.user_id:
        ws_message = {
            "mime_type": "application/json",
            "role": "ui",
            "data": {
                "type": "booking_result",
                "result": result
            }
        }
        await websocket_manager.send_json(request.user_id, ws_message)

    if result.get("status_code") == 200:
        if request.user_id:
                try:
                    await cache_handler.remove_key(f"handle:{request.user_id}")
                    logger.info(f"--- Session handle cleared for User={request.user_id} after doctor booking ---")
                except Exception as e:
                    logger.error(f"Failed to clear doctor session handle: {e}")

                # --- TRIGGER IMMEDIATE UPLOAD ---
                try:
                    logger.info(f"[Doctor Booking Success] Fetching session data for {request.user_id} to upload...")
                    session_data = await SessionRepository.get_session_data(request.user_id)
                    if session_data:
                        from datetime import datetime
                        session_data["ended_at"] = datetime.utcnow().isoformat()
                        
                        logger.info(f"[Doctor Booking Success] Data found. Triggering immediate upload...")
                        
                        # Extract IDs - Check top level, inside 'data' dict, or 'data' list
                        data_payload = result.get("data")
                        if isinstance(data_payload, list) and len(data_payload) > 0:
                            data_obj = data_payload[0]
                        elif isinstance(data_payload, dict):
                            data_obj = data_payload
                        else:
                            data_obj = result
                            
                        p_id = data_obj.get("patient_id") or result.get("patient_id") or 0
                        app_id = data_obj.get("id") or data_obj.get("appointment_id") or result.get("id") or result.get("appointment_id") or 0
                        logger.info(f"[Doctor Booking Success] Extracted p_id={p_id}, app_id={app_id} from data_payload type={type(data_payload)}")
                        
                        # Set appointment_id at top level for Frontend
                        result["appointment_id"] = app_id
                        
                        await UploadService.upload_session_data_safe(request.user_id, session_data, patient_id=p_id, appointment_id=app_id)
                        SessionRepository.clear_session(request.user_id)
                    else:
                        logger.warning(f"[Doctor Booking Success] No session data found for {request.user_id} to upload.")
                except Exception as e:
                    logger.error(f"[Doctor Booking Success] Failed to trigger immediate upload for {request.user_id}: {e}")

        try:
            user_language = request.patient_form_data.get("language", "English")
            
            # 1. Try S3 URL first
            s3_url = await AudioService.get_s3_audio_url("booking", user_language)
            if s3_url:
                result["audio_url"] = s3_url
                result["language"] = user_language
                result["intent"] = "booking"
            else:
                 logger.warning(f"No booking audio found (S3 Only) for {user_language} in Doctor mode.")
                
        except Exception as e:
            logger.error(f"Failed to attach doctor success audio: {e}", exc_info=True)

    return result

@router.post("/verify-patient")
async def verify_patient_endpoint(request: PatientLookupRequest):
    url = f"{Config.AIMR_BOOKING_URL}/patient/phone/{request.phone_number}"
    async with httpx.AsyncClient(timeout=15.0) as client:
        for attempt in range(3):
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    return resp.json()
                else:
                    logger.warning(f"[Verify Patient] Failed attempt {attempt+1}")
            except Exception as e:
                logger.warning(f"[Verify Patient] Error: {e}")
            
            if attempt < 2: await asyncio.sleep(1)
                
    return {"status": "error", "message": "External service unavailable"}

@router.get("/generate-otp")
async def generate_otp_endpoint(phonenumber: str, type: int, doc_name: str = "", doctor_id: str = ""):
    api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
    
    actual_doc_name = doc_name
    
    # If we have a doctor_id, let's try to fetch the real name
    if doctor_id:
        try:
            details_url = f"{Config.API_BASE_URL}{api_path}/doctor/details/{doctor_id}"
            async with httpx.AsyncClient(timeout=5.0) as client:
                d_resp = await client.get(details_url, headers=Config.get_headers())
                if d_resp.status_code == 200:
                    d_data = d_resp.json().get("data", {})
                    fetched_name = d_data.get("name") or d_data.get("doctor_name")
                    if fetched_name:
                        actual_doc_name = fetched_name
                        logger.info(f"[Doctor OTP] Fetched real doctor name: {actual_doc_name}")
        except Exception as e:
            logger.warning(f"[Doctor OTP] Failed to fetch doctor name for {doctor_id}: {e}")

    # Fallback to Config if still no valid name
    if not actual_doc_name:
        actual_doc_name = Config.DOCTOR_NAME or ""

    url = f"{Config.API_BASE_URL}/generate-otp"
    params = { "phonenumber": phonenumber, "type": type, "doc_name": actual_doc_name }
    print(f"[Doctor OTP Debug] Final params being sent: {params}")
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.get(url, params=params)
            return json.loads(resp.text) if resp.status_code == 200 else {"status":"error"}
        except: return {"status":"error"}

@router.get("/otp-verify-booking-appointment")
async def otp_verify_booking_appointment(otp: str, phonenumber: str):
    api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
    url = f"{Config.API_BASE_URL}/otp-verify-booking-appointment"
    params = {"otp": otp, "phonenumber": phonenumber}
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.get(url, params=params)
            return resp.json() if resp.status_code == 200 else {"status":"error"}
        except: return {"status":"error"}

@router.post("/find_available_slots")
async def find_available_slots_endpoint(request: SlotRequest):
    url = f"{Config.AIMR_BOOKING_URL}/find-time-slot"
    payload = {
        "doctor_id": request.doctor_id,
        "date": request.date,
        "consultation_mode": request.consultation_mode,
        "consultation_type": request.consultation_type,
        "latitude": request.coordinates.get("latitude"),
        "longitude": request.coordinates.get("longitude")
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.post(url, json=payload)
            return resp.json() if resp.status_code == 200 else {"msg": "No slots."}
        except: return {"msg": "Error"}
