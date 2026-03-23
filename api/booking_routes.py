from fastapi import APIRouter, Request
from domain.models import BookingRequest, PatientLookupRequest, SlotRequest, ClinicDetailsRequest, DoctorDetailsRequest
from infrastructure.config import Config

# Import handlers from separate files
# Using local imports inside functions to avoid circularity if any (though unlikely here)
from api.booking_routes_clinic import get_clinic_details as clinic_details_handler
from api.booking_routes_clinic import direct_booking_endpoint as clinic_booking_handler
from api.booking_routes_clinic import verify_patient_endpoint as clinic_verify_handler
from api.booking_routes_clinic import generate_otp_endpoint as clinic_otp_gen_handler
from api.booking_routes_clinic import otp_verify_booking_appointment as clinic_otp_verify_handler
from api.booking_routes_clinic import find_available_slots_endpoint as clinic_slots_handler

from api.booking_routes_doctor import get_doctor_details as doctor_details_handler
from api.booking_routes_doctor import direct_booking_endpoint as doctor_booking_handler
from api.booking_routes_doctor import verify_patient_endpoint as doctor_verify_handler
from api.booking_routes_doctor import generate_otp_endpoint as doctor_otp_gen_handler
from api.booking_routes_doctor import otp_verify_booking_appointment as doctor_otp_verify_handler
from api.booking_routes_doctor import find_available_slots_endpoint as doctor_slots_handler

router = APIRouter()

@router.post("/clinic/details")
async def get_clinic_details(request: ClinicDetailsRequest):
    return await clinic_details_handler(request)

@router.post("/doctor/details")
async def get_doctor_details(request: DoctorDetailsRequest):
    return await doctor_details_handler(request)

@router.post("/book-appointment")
async def book_appointment(request: BookingRequest):
    """Dispatch booking request to either clinic or doctor handler."""
    # If doctor_id is present, we prefer doctor bot logic
    if request.doctor_id:
        return await doctor_booking_handler(request)
    return await clinic_booking_handler(request)

@router.post("/verify-patient")
async def verify_patient(request: PatientLookupRequest):
    # Shared logic usually, but we dispatch to clinic as default or doctor if needed
    # (Original bots had identical logic for this)
    return await clinic_verify_handler(request)

@router.get("/generate-otp")
async def generate_otp(phonenumber: str, type: int, doc_name: str = "", doctor_id: str = ""):
    # Dispatch to doctor handler if doctor_id/doctor_name hint exists
    # If doc_name is provided, we assume it is a doctor bot as clinic bot does not require it.
    is_doctor_request = bool(doctor_id or Config.DOCTOR_ID or (doc_name and doc_name.strip()))
    
    from infrastructure.logger import logger
    logger.info(f"[OTP-Dispatch] Dispatching request for {phonenumber} (is_doctor={is_doctor_request}, doc_name='{doc_name}')")
    
    if is_doctor_request:
        return await doctor_otp_gen_handler(phonenumber, type, doc_name, doctor_id or Config.DOCTOR_ID)
    return await clinic_otp_gen_handler(phonenumber, type, doc_name)

@router.get("/otp-verify-booking-appointment")
async def verify_otp(otp: str, phonenumber: str, doctor_id: str = ""):
    # Similar dispatch logic for verification if needed (though usually logic is shared)
    if doctor_id or Config.DOCTOR_ID:
         return await doctor_otp_verify_handler(otp, phonenumber)
    return await clinic_otp_verify_handler(otp, phonenumber)

@router.post("/find_available_slots")
async def find_available_slots(request: SlotRequest):
    """Dispatch slot finding request."""
    if request.doctor_id:
        return await doctor_slots_handler(request)
    return await clinic_slots_handler(request)
