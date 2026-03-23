import asyncio
import base64
import json
import httpx
from fastapi import APIRouter
from infrastructure.logger import logger
from infrastructure.database import cache_handler
from infrastructure.config import Config
from domain.models import BookingRequest, PatientLookupRequest, SlotRequest, ClinicDetailsRequest
from services.booking_service_clinic import BookingServiceClinic
from services.audio_service import AudioService
from services.upload_service import UploadService
from repositories.session_repo import SessionRepository
from infrastructure.websocket_manager import websocket_manager

router = APIRouter()

@router.post("/clinic/details")
async def get_clinic_details(request: ClinicDetailsRequest):
    """
    Retrieves clinic details based on clinic_id.
    """
    logger.info(f"--- CLINIC DETAILS API CALLED for ClinicID: {request.clinic_id} ---")
    
    url = f"{Config.CLINIC_DETAILS_URL}/api/clinic/details"
    payload = request.dict()

    async with httpx.AsyncClient(timeout=10.0) as client:
        for attempt in range(3):
            try:
                resp = await client.post(url, json=payload, headers=Config.get_headers())
                if resp.status_code == 200:
                    data = resp.json()
                    logger.info(f"[Clinic Details] Success: {data}")
                    return data
                else:
                    logger.warning(f"[Clinic Details] Failed attempt {attempt+1}: Status {resp.status_code} - {resp.text}")
            except Exception as e:
                logger.warning(f"[Clinic Details] Error attempt {attempt+1}: {e}")
            
            if attempt < 2:
                await asyncio.sleep(1)

    return {
        "status": 500,
        "msg": "Failed to fetch clinic details from external service.",
        "data": None
    }

@router.post("/book-appointment")
async def direct_booking_endpoint(request: BookingRequest):
    """
    Booking endpoint for Clinic Bot.
    """
    logger.info(f"--- CLINIC BOOKING API CALLED for DocID: {request.doctor_id} ---")
    
    result = await BookingServiceClinic.book_appointment(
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
                    logger.info(f"--- Session handle cleared for User={request.user_id} after clinic booking ---")
                except Exception as e:
                    logger.error(f"Failed to clear clinic session handle: {e}")

                # --- TRIGGER IMMEDIATE UPLOAD ---
                try:
                    logger.info(f"[Clinic Booking Success] Fetching session data for {request.user_id} to upload...")
                    session_data = await SessionRepository.get_session_data(request.user_id)
                    if session_data:
                        from datetime import datetime
                        session_data["ended_at"] = datetime.utcnow().isoformat()
                        
                        logger.info(f"[Clinic Booking Success] Data found. Triggering immediate upload...")
                        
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
                        logger.info(f"[Clinic Booking Success] Extracted p_id={p_id}, app_id={app_id} from data_payload type={type(data_payload)}")
                        
                        # Set appointment_id at top level for Frontend
                        result["appointment_id"] = app_id
                        
                        await UploadService.upload_session_data_safe(request.user_id, session_data, patient_id=p_id, appointment_id=app_id)
                        SessionRepository.clear_session(request.user_id)
                    else:
                        logger.warning(f"[Clinic Booking Success] No session data found for {request.user_id} to upload.")
                except Exception as e:
                    logger.error(f"[Clinic Booking Success] Failed to trigger immediate upload for {request.user_id}: {e}")

        try:
            user_language = request.patient_form_data.get("language", "English")
            
            # 1. Try S3 URL first
            # 1. Try S3 URL first
            s3_url = await AudioService.get_s3_audio_url("booking", user_language)
            if s3_url:
                result["audio_url"] = s3_url
                result["language"] = user_language
                result["intent"] = "booking"
            else:
                 logger.warning(f"No booking audio found (S3 Only) for {user_language} in Clinic mode.")
                
        except Exception as e:
            logger.error(f"Failed to attach clinic success audio: {e}", exc_info=True)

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
                    logger.warning(f"[Verify Patient] Failed attempt {attempt+1}: Status {resp.status_code}")
            except Exception as e:
                logger.warning(f"[Verify Patient] Error attempt {attempt+1}: {e}")
            
            if attempt < 2:
                await asyncio.sleep(1)
                
    return {"status": "error", "message": "External service unavailable after 3 attempts"}

@router.get("/generate-otp")
async def generate_otp_endpoint(phonenumber: str, type: int, doc_name: str = ""):
    api_path = Config.API_BASE_PATH.replace("/clinic-bot/", "")
    url = f"{Config.API_BASE_URL}/generate-otp"
    params = { "phonenumber": phonenumber, "type": type }
    print(url, params)
    async with httpx.AsyncClient(timeout=30.0) as client:
        for attempt in range(3):
            try:
                resp = await client.get(url, params=params)
                print(resp.text)
                if resp.status_code == 200:
                    return json.loads(resp.text)
                else:
                    logger.warning(f"[Generate OTP] Failed attempt {attempt+1}: Status {resp.status_code}")
            except Exception as e:
                logger.warning(f"[Generate OTP] Error attempt {attempt+1}: {e}")
            
            if attempt < 2:
                await asyncio.sleep(1)

    return {"status": "error", "message": "OTP Service unavailable after 3 retries"}

@router.get("/otp-verify-booking-appointment")
async def otp_verify_booking_appointment(otp: str, phonenumber: str):
    api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
    url = f"{Config.API_BASE_URL}/otp-verify-booking-appointment"
    params = {"otp": otp, "phonenumber": phonenumber}
    
    async with httpx.AsyncClient(timeout=30.0) as client:
        for attempt in range(3):
            try:
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    return resp.json()
                else:
                    logger.warning(f"[Verify OTP] Failed attempt {attempt+1}: Status {resp.status_code}")
            except Exception as e:
                logger.warning(f"[Verify OTP] Error attempt {attempt+1}: {e}")
            
            if attempt < 2:
                await asyncio.sleep(1)

    return {"status": "error", "message": "Verification Service unavailable after 3 retries"}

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

    logger.info(f"[Find Slots] Requesting URL: {url}")
    logger.info(f"[Find Slots] Payload: {json.dumps(payload)}")

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.post(url, json=payload)
            logger.info(f"[Find Slots] Response Status: {resp.status_code}")
            logger.info(f"[Find Slots] Response Content: {resp.text}")
            
            if resp.status_code == 200:
                return resp.json()
            else:
                logger.warning(f"[Find Slots] External API failed: {resp.status_code}")
                return {"msg": "No available slots.", "data": {"available_slot": []}}
        except Exception as e:
            logger.error(f"[Find Slots] Error: {e}")
            return {"msg": "Error fetching slots", "data": {"available_slot": []}}
