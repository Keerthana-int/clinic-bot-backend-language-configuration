import httpx
import json
from datetime import datetime
from google.genai.types import FunctionDeclaration, Tool
from infrastructure.logger import logger
from infrastructure.config import Config
from domain.models import (
    Doctor, ValidateDateTimeArgs, FindSlotsArgs, 
    ShowBookingConfirmationArgs, GetConsultationTypesArgs, GetClinicsArgs,
    ValidationResponse, ConsultationTypesResponse, ClinicOptionsResponse,
    MeetingTypesResponse, SlotResponse, SlotErrorResponse, BookingConfirmationResponse,
    ToolErrorResponse, Clinic
)
import asyncio
from typing import List, Dict, Any, Union
from pydantic import BaseModel
from repositories.session_repo import SessionRepository
from infrastructure.logger import session_context
from services.utils import parse_date_flexible, parse_time_flexible

class ToolServiceDoctor:
    @staticmethod
    def _time_to_minutes(time_str: str) -> int:
        try:
            hours, minutes = map(int, time_str.split(':'))
            return hours * 60 + minutes
        except ValueError:
            return -1

    @staticmethod
    async def sync_doctor_data_to_cache(cache_handler, doctor_id: str):
        if not doctor_id: return
        # The doctor details endpoint does not use the /clinic-bot prefix.
        api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
        url = f"{Config.API_BASE_URL}{api_path}/doctor/details/{doctor_id}"
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.get(url, headers=Config.get_headers())
                resp.raise_for_status()
                data = resp.json().get("data", {})
                if data:
                    if "name" in data and "doctor_name" not in data: data["doctor_name"] = data["name"]
                    if "doctor_name" in data and "name" not in data: data["name"] = data["doctor_name"]
                    if "profile_image" in data and "doctor_photo" not in data: data["doctor_photo"] = data["profile_image"]
                    if "doctor_photo" in data and "profile_image" not in data: data["profile_image"] = data["doctor_photo"]
                    if "speciality" in data and "doctor_speciality" not in data: data["doctor_speciality"] = data["speciality"]
                    if "doctor_speciality" in data and "speciality" not in data: data["speciality"] = data["doctor_speciality"]

                    valid_doctor = Doctor(**data).dict()
                    cache_key = f"doctor:{doctor_id}:details"
                    await cache_handler.set_value(cache_key, valid_doctor)
            except Exception as e:
                logger.error(f"[Sync Error] Failed to refresh doctor cache: {e}")

    @staticmethod
    async def execute_tool(name: str, args: dict, cache_handler, clinic_id: str = None) -> Union[BaseModel, Dict]:
        logger.info(f"[Tool Router Doctor] Executing: {name} | Args: {args}")

        if name == 'validate_appointment_date_and_time':
            try:
                parsed_args = ValidateDateTimeArgs(**args)
                return await ToolServiceDoctor._validate_date_time_logic(parsed_args)
            except Exception as e:
                return ToolErrorResponse(error=f"Error: {e}")

        elif name == 'get_consultation_types':
            try:
                parsed_args = GetConsultationTypesArgs(**args)
                return await ToolServiceDoctor._get_consultation_types_doctor_logic(parsed_args.doctor_id, parsed_args.clinic_id, clean_names=True)
            except Exception as e:
                 return ToolErrorResponse(error=f"Error: {e}")

        elif name == 'get_meeting_types':
            return MeetingTypesResponse(consultations=["In-Person", "Tele-Consultation"])

        elif name == 'get_clinics':
            try:
                parsed_args = GetClinicsArgs(**args)
                target_did = parsed_args.doctor_id
                if "DOC_" not in target_did: target_did = f"DOC_{target_did}"
                cache_key = f"doctor:{target_did}:details"
                doctor_data = await cache_handler.get_value(cache_key)
                if not doctor_data:
                    await ToolServiceDoctor.sync_doctor_data_to_cache(cache_handler, target_did)
                    doctor_data = await cache_handler.get_value(cache_key)
                if doctor_data and isinstance(doctor_data, dict):
                    clinics_data = doctor_data.get("clinics", [])
                    return ClinicOptionsResponse(clinics=[Clinic(**c) for c in clinics_data])
                return ClinicOptionsResponse(clinics=[])
            except Exception as e:
                return ToolErrorResponse(error=f"Error: {e}")

        elif name == 'find_available_slots':
            try:
                # LLM might not provide clinic_name if it only has clinic_id
                target_cid = args.get("clinic_id")
                target_did = args.get("doctor_id")
                if target_cid and not args.get("clinic_name") and target_did:
                    cid_clean = target_cid.replace("CID_", "")
                    if "_" in cid_clean: cid_clean = cid_clean.split("_")[1]
                    doc_cache_key = f"doctor:{target_did}:details"
                    doc_data = await cache_handler.get_value(doc_cache_key)
                    if doc_data and isinstance(doc_data, dict):
                        for c in doc_data.get("clinics", []):
                            if str(c.get("clinic_id")) == str(cid_clean):
                                args["clinic_name"] = c.get("clinic_name")
                                break
                parsed_args = FindSlotsArgs(**args)
                result = await ToolServiceDoctor._find_available_slots_doctor_logic(parsed_args)
                user_id = session_context.get()
                if user_id and isinstance(result, SlotResponse) and result.suggested_slots:
                    await cache_handler.set_value(f"doctor_session:{user_id}:suggested_slots", result.suggested_slots)
                return result
            except Exception as e:
                 return ToolErrorResponse(error=f"Error: {e}")

        elif name == 'show_booking_confirmation':
            try:
                parsed_args = ShowBookingConfirmationArgs(**args)
                user_id = session_context.get()
                if user_id:
                    suggested_slots = await cache_handler.get_value(f"doctor_session:{user_id}:suggested_slots")
                    if suggested_slots and isinstance(suggested_slots, list):
                        try:
                            clean_selected = parse_time_flexible(parsed_args.selected_time)
                            clean_suggested = [parse_time_flexible(s) for s in suggested_slots]
                            
                            if clean_selected not in clean_suggested:
                                slots_str = ", ".join(clean_suggested)
                                return ToolErrorResponse(
                                    error=f"Validation Failed: The time '{parsed_args.selected_time}' is invalid because it is not in the suggested slots. You MUST NOT confirm the booking. You MUST explicitly state the available slots verbally and ask them to choose one of those: {slots_str}."
                                )
                        except Exception as parse_err:
                            logger.error(f"Time parse error during slot validation: {parse_err}")

                return BookingConfirmationResponse(status="ready_to_book", summary=parsed_args)
            except Exception as e:
                return ToolErrorResponse(error=f"Error: {e}")

        return ToolErrorResponse(error=f"Tool '{name}' not found.")

    @staticmethod
    async def _validate_date_time_logic(args: ValidateDateTimeArgs) -> ValidationResponse:
        try:
            date_str = parse_date_flexible(args.appointment_date)
            time_str = parse_time_flexible(args.appointment_time)
            
            target_dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
            if target_dt < datetime.now(): return ValidationResponse(status="past_datetime")
            return ValidationResponse(status="valid_datetime")
        except Exception: return ValidationResponse(status="invalid_format")

    @staticmethod
    async def _get_consultation_types_doctor_logic(doctor_id: str, clinic_id: str, clean_names: bool = False) -> ConsultationTypesResponse:
        cid_clean = clinic_id.replace("CID_", "")
        if "_" in cid_clean: cid_clean = cid_clean.split("_")[1]
        did_clean = doctor_id.replace("DOC_", "") if "DOC_" in doctor_id else doctor_id
        composite_id = f"CID_{cid_clean}_D{did_clean}"
        # Use the base API path without /clinic-bot prefix for consultations.
        api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
        url = f"{Config.API_BASE_URL}{api_path}/consultations_doctor_id/{composite_id}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            for attempt in range(3):
                try:
                    resp = await client.get(url, headers=Config.get_headers())
                    resp.raise_for_status()
                    data = resp.json()
                    raw = data.get("data", {}).get("consultations", [])
                    if clean_names:
                        for c in raw: c["consultation_name"] = c.get("consultation_name", "").replace("\xa0", " ").strip()
                    return ConsultationTypesResponse(consultations=raw)
                except Exception:
                    if attempt < 2: await asyncio.sleep(1)
            return ConsultationTypesResponse(consultations=[])

    @staticmethod
    async def _find_available_slots_doctor_logic(args: FindSlotsArgs) -> Union[SlotResponse, SlotErrorResponse]:
        logger.info(f"[TOOL] Finding slots | Doc: {args.doctor_name} | Date: {args.appointment_date} | Clinic Name Filter: {args.clinic_name}")

        try:
            # Capture Doctor Name early if provided by LLM
            user_id = session_context.get()
            if user_id and args.doctor_name:
                SessionRepository.update_session_metadata(
                    session_id=user_id,
                    doctor_name=args.doctor_name,
                    doctor_id=args.doctor_id
                )
        except Exception as e:
             logger.warning(f"[TOOL WARNING] Failed to update session metadata in find slots: {e}")

        target_cid = args.clinic_id
        
        # 0. Ensure we have a Clinic ID if only Name is provided
        if not target_cid and args.clinic_name and args.doctor_id:
             try:
                 did_key = args.doctor_id if "DOC_" in args.doctor_id else f"DOC_{args.doctor_id}"
                 doc_cache_key = f"doctor:{did_key}:details"
                 # We assume cache is populated or we accept we might miss it (syncing here is complex async inside tool)
                 # Ideally execute_tool ensured sync.
                 # Let's try to lookup in global doctor cache if needed, but for now rely on what's available
                 # in typical flow "get_clinics" is called before this.
                 pass # Logic to resolve ID from Name could be added here if critical
             except Exception: pass

        # 1. Normalize Consultation Type (Match exact DB string)
        try:
            if target_cid:
                # Use clean_names=False to get exact DB strings for matching
                valid_types_resp = await ToolServiceDoctor._get_consultation_types_doctor_logic(args.doctor_id, target_cid, clean_names=False)
                if valid_types_resp and valid_types_resp.consultations:
                     input_type_clean = args.consultation_type.lower().replace("\xa0", " ").strip()
                     for vt in valid_types_resp.consultations:
                         db_name = vt.get("consultation_name", "")
                         db_name_clean = db_name.lower().replace("\xa0", " ").strip()
                         if db_name_clean == input_type_clean:
                             logger.info(f"[TOOL] Normalized consultation type: '{args.consultation_type}' -> '{db_name}'")
                             args.consultation_type = db_name
                             break
        except Exception as e:
            logger.warning(f"[TOOL WARNING] Failed to normalize consultation type: {e}")

        # Use the base API path without /clinic-bot prefix for finding slots.
        api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
        url = f"{Config.API_BASE_URL}{api_path}/find_available_slots"
        
        try:
            try:
                # Flexible Parse
                clean_date = parse_date_flexible(args.appointment_date)
                dt_obj = datetime.strptime(clean_date, "%Y-%m-%d")
            except ValueError:
                return SlotResponse(status="no_slots", suggested_slots=[], message="Invalid date format.")
                
            fmt_date = dt_obj.strftime("%Y-%m-%d")
            
            # Construct Composite Doctor ID
            # "doctor_id is joining of the selected clinic... example CID_78 and DOC_67 -> CID_78_D67"
            cid_clean = target_cid.replace("CID_", "") if target_cid else ""
            if "_" in cid_clean: cid_clean = cid_clean.split("_")[1]
            
            did_clean = args.doctor_id.replace("DOC_", "") if "DOC_" in args.doctor_id else args.doctor_id
            
            # If clinic_id is missing, this composite ID will be malformed (CID__D67). 
            # We assume clinic_id is present as per user scenario.
            composite_id = f"CID_{cid_clean}_D{did_clean}"

            payload = {
                "doctor_id": composite_id,
                "date": fmt_date,
                "consultation_mode": args.consultation_mode,
                "consultation_type": args.consultation_type,
                "coordinates": {
                    "latitude": args.latitude or 0,
                    "longitude": args.longitude or 0
                }
            }

            async with httpx.AsyncClient(timeout=10.0) as client:
                for attempt in range(3):
                    try:
                        resp = await client.post(url, json=payload, headers=Config.get_headers())
                        data = resp.json()
                        
                        if resp.status_code == 200:
                            if data.get("msg") == "No available slots for the selected doctor and date.":
                                return SlotResponse(status="no_slots", suggested_slots=[], message="No slots available. Please try a different date.")
                            
                            response_data = data.get("data", {}) or {}
                            available_slots = response_data.get("available_slot", [])
                            
                            if not available_slots:
                                 return SlotResponse(status="no_slots", suggested_slots=[], message="No slots available.")

                            # Extract details from response or args
                            found_cid = str(response_data.get("clinic_id") or target_cid or "")
                            found_target_id = str(response_data.get("clinic_target_id") or "")
                            
                            # Lookup Consultation Details
                            consultation_details = {}
                            try:
                                cid_for_lookup = found_cid if found_cid else target_cid
                                if cid_for_lookup:
                                    cons_response = await ToolServiceDoctor._get_consultation_types_doctor_logic(args.doctor_id, cid_for_lookup, clean_names=False)
                                    if cons_response and cons_response.consultations:
                                        target_type_name = args.consultation_type
                                        for cons in cons_response.consultations:
                                            c_name = cons.get("consultation_name")
                                            if c_name and c_name.lower().strip() == target_type_name.lower().strip():
                                                consultation_details = cons
                                                logger.info(f"[TOOL] Found consultation details for '{target_type_name}'")
                                                break
                            except Exception as e:
                                logger.warning(f"[TOOL WARNING] Failed to lookup consultation details: {e}")

                            timed_slots = [s for s in available_slots if ':' in s]
                            walkin_slots = [s for s in available_slots if s.startswith('walkin')]
                            
                            if timed_slots:
                                clean_time_req = parse_time_flexible(args.appointment_time)
                                preferred_mins = ToolServiceDoctor._time_to_minutes(clean_time_req)
                                timed_slots.sort(key=lambda s: abs(ToolServiceDoctor._time_to_minutes(s) - preferred_mins))
                                best = timed_slots[:3]; best.sort()
                                
                                return SlotResponse(
                                    suggested_slots=best,
                                    clinic_name=response_data.get("clinic_name") or args.clinic_name,
                                    clinic_id=found_cid,
                                    clinic_target_id=found_target_id,
                                    consultation_details=consultation_details,
                                    date=response_data.get("date"),
                                    original_requested_date=response_data.get("original_requested_date"),
                                    date_changed=response_data.get("date_changed", False),
                                    message=None if response_data.get("date_changed") else response_data.get("message")
                                )
                            elif walkin_slots:
                                message = response_data.get("message") or "Only walk-in slots available."
                                return SlotResponse(
                                    status="walkin_only",
                                    suggested_slots=[],
                                    message=None if response_data.get("date_changed") else message,
                                    clinic_name=response_data.get("clinic_name") or args.clinic_name,
                                    consultation_details=consultation_details,
                                     date=response_data.get("date"),
                                    original_requested_date=response_data.get("original_requested_date"),
                                    date_changed=response_data.get("date_changed", False)
                                )

                        resp.raise_for_status()
                    except Exception as e:
                         if attempt < 2: await asyncio.sleep(1)
            return SlotResponse(status="no_slots", suggested_slots=[], message="No slots available.")
        except Exception:
            return SlotResponse(status="no_slots", suggested_slots=[], message="Error searching slots.")

    @staticmethod
    def get_tools_definition():
        return Tool(function_declarations=[
            FunctionDeclaration(
                name='validate_appointment_date_and_time',
                description='Validates if a date and time is in the future.',
                parameters={"type": "object", "properties": {"appointment_date": {"type": "string"}, "appointment_time": {"type": "string"}}, "required": ["appointment_date", "appointment_time"]}
            ),
            FunctionDeclaration(
                name='get_consultation_types',
                description='Fetches consultation types for a doctor and Clinic.',
                parameters={"type": "object", "properties": {"doctor_id": {"type": "string"}, "clinic_id": {"type": "string"}}, "required": ["doctor_id", "clinic_id"]}
            ),
            FunctionDeclaration(
                name='get_meeting_types',
                description="Gets meeting types.",
                parameters={"type": "object", "properties": {}}
            ),
            FunctionDeclaration(
                name='get_clinics',
                description='Fetches clinics for a doctor.',
                parameters={"type": "object", "properties": {"doctor_id": {"type": "string"}}, "required": ["doctor_id"]}
            ),
            FunctionDeclaration(
                name='show_booking_confirmation',
                description="Displays final booking details.",
                parameters={
                    "type": "object",
                    "properties": {
                        "doctor_name": {"type": "string"}, "doctor_id": {"type": "string"},
                        "clinic_name": {"type": "string"}, "selected_time": {"type": "string"},
                        "selected_date": {"type": "string"}, "selected_consultation_object": {"type": "object"}
                    },
                    "required": ["doctor_name", "doctor_id", "clinic_name", "selected_time", "selected_date", "selected_consultation_object"]
                }
            ),
            FunctionDeclaration(
                name='find_available_slots',
                description='Finds appointment slots.',
                parameters={
                    "type": "object",
                    "properties": {
                        "appointment_time": {"type": "string"}, "appointment_date": {"type": "string"},
                        "doctor_id": {"type": "string"}, "doctor_name": {"type": "string"},
                        "consultation_mode": {"type": "string"}, "consultation_type": {"type": "string"},
                        "clinic_id": {"type": "string"}, "clinic_name": {"type": "string"},
                        "latitude": {"type": "number"}, "longitude": {"type": "number"}
                    },
                    "required": ["appointment_time", "appointment_date", "doctor_id", "doctor_name", "consultation_mode", "consultation_type"]
                }
            )
        ])
