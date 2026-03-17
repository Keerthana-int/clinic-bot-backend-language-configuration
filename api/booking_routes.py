from fastapi import APIRouter
from domain.models import BookingRequest, PatientLookupRequest, SlotRequest, ClinicDetailsRequest, DoctorDetailsRequest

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
async def generate_otp(phonenumber: str, type: int, doc_name: str):
    return await clinic_otp_gen_handler(phonenumber, type, doc_name)

@router.get("/otp-verify-booking-appointment")
async def verify_otp(otp: str, phonenumber: str):
    return await clinic_otp_verify_handler(otp, phonenumber)

@router.post("/find_available_slots")
async def find_available_slots(request: SlotRequest):
    """Dispatch slot finding request."""
    if request.doctor_id:
        return await doctor_slots_handler(request)
    return await clinic_slots_handler(request)
