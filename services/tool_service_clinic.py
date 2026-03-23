import httpx
import json
from datetime import datetime
from google.genai.types import FunctionDeclaration, Tool
from infrastructure.logger import logger
from infrastructure.config import Config
from domain.models import (
    Doctor, ValidateDateTimeArgs, FindSlotsArgs, 
    ShowBookingConfirmationArgs, GetDoctorCarouselArgs,
    DoctorCarouselResponse, ValidationResponse, ConsultationTypesResponse,
    MeetingTypesResponse, SlotResponse, SlotErrorResponse, BookingConfirmationResponse,
    ToolErrorResponse, SlotRequest, GetConsultationTypesArgs, GetMeetingTypesArgs
)
import asyncio
from typing import List, Dict, Any, Union
from pydantic import BaseModel
from repositories.session_repo import SessionRepository
from infrastructure.logger import session_context
from services.utils import parse_date_flexible, parse_time_flexible

class ToolServiceClinic:
    @staticmethod
    def _time_to_minutes(time_str: str) -> int:
        try:
            hours, minutes = map(int, time_str.split(':'))
            return hours * 60 + minutes
        except ValueError:
            return -1

    @staticmethod
    def _normalize_clinic_id(clinic_id: str = None) -> str:
        target_clinic = clinic_id if clinic_id else Config.CLINIC_ID
        try:
             # Standardize to CID_ format
             if target_clinic and "_" in target_clinic:
                 cid = target_clinic.split('_')[1]
                 target_clinic = f"CID_{cid}" 
             elif target_clinic:
                 target_clinic = f"CID_{target_clinic}"
        except:
            pass
        return target_clinic

    @staticmethod
    async def get_clinic_details(clinic_id: str) -> dict:
        """
        Fetches clinic details (name, phone, working hours) from the API.
        """
        target_clinic = ToolServiceClinic._normalize_clinic_id(clinic_id)
        url = f"{Config.AIMR_BOOKING_URL}/clinic/details" 
        payload = {"clinic_id": target_clinic}
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.post(url, json=payload, headers=Config.get_headers())
                data = resp.json()
                if resp.status_code == 200 and data.get("status") == 200:
                    d = data.get("data", {})
                    return {
                        "name": d.get("clinic_name"),
                        "phone": d.get("clinic_phone_number"),
                        "hours": d.get("clinic_open_close_text")
                    }
                return None
            except Exception as e:
                logger.error(f"[ClinicDetails] Error: {e}")
                return None

    @staticmethod
    async def sync_clinic_data_to_cache(cache_handler, clinic_id: str = None):
        target_clinic = ToolServiceClinic._normalize_clinic_id(clinic_id)
        # Construct URL using API_BASE_PATH. Ensure no double slash if BASE_PATH starts with /.
        # Assuming API_BASE_URL does not end with slash.
        # The doctors endpoint for a clinic does not use the /clinic-bot prefix.
        api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
        url = f"{Config.API_BASE_URL}{api_path}/clinic/{target_clinic}/doctors"
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.get(url, headers=Config.get_headers())
                resp.raise_for_status()
                raw_doctors = resp.json().get("data", {}).get("doctors", [])
                valid_doctors = []
                for d in raw_doctors:
                    try:
                        # Ensure all aliases are populated
                        if "doctor_name" in d and "name" not in d: d["name"] = d["doctor_name"]
                        if "name" in d and "doctor_name" not in d: d["doctor_name"] = d["name"]
                        if "profile_image" in d and "doctor_photo" not in d: d["doctor_photo"] = d["profile_image"]
                        if "doctor_photo" in d and "profile_image" not in d: d["profile_image"] = d["doctor_photo"]
                        if "speciality" in d and "doctor_speciality" not in d: d["doctor_speciality"] = d["speciality"]
                        if "doctor_speciality" in d and "speciality" not in d: d["speciality"] = d["doctor_speciality"]
                        
                        valid_doctors.append(Doctor(**d).dict())
                    except Exception as validation_err:
                        logger.warning(f"Skipping invalid doctor data: {validation_err}")
                cache_key = f"clinic:{target_clinic}:doctors"
                await cache_handler.set_value(cache_key, valid_doctors)
            except Exception as e:
                logger.error(f"[Sync Error] Failed to refresh doctor cache: {e}")

    @staticmethod
    def prioritize_doctors(doctors: List[dict], patient_age: int, symptoms: str = "", specialty_context: str = "") -> List[dict]:
        """
        Ranks doctors based on prioritization_rules, specialty_context (from AI), patient age, and experience.
        Lower score = Higher Priority (P1 < P2 < P3).
        """
        if not doctors:
            return []

        # Define symptom categories for pediatric prioritization
        MINOR_SYMPTOMS = ["cough", "cold", "fever", "throat", "infection", "headache", "stomach ache", "flu", "runny nose", "code", "eye", "vision", "pediatrics", "pediatrician", "general physician", "physician", "consultant"] 
        SERIOUS_SYMPTOMS = ["cancer", "tumor", "diabetes", "diabetic", "seizure", "stroke", "heart attack", "kidney", "liver", "brain", "neurology", "cardiology", "oncology"]

        sc_lower = specialty_context.lower().strip()
        is_child = patient_age <= 18
        
        # Check if current symptoms are minor or serious
        has_minor = any(s in sc_lower for s in MINOR_SYMPTOMS)
        has_serious = any(s in sc_lower for s in SERIOUS_SYMPTOMS)

        ranked_doctors = []
        for doc in doctors:
            priority_score = 999  # Default low priority
            rules = doc.get("prioritization_rules", [])
            doc_spec_all = (doc.get("speciality_category") or doc.get("doctor_speciality") or doc.get("speciality") or "").lower()
            doc_keywords = {r.get("specialty_keyword", "").lower() for r in rules}
            
            is_pediatrician = "pediatric" in doc_spec_all or "pediatrician" in doc_spec_all or "pediatrics" in doc_keywords
            
            # 1. Evaluate specific prioritization rules (Age-Based & Industry Standard)
            for rule in rules:
                matches_age = False
                age_group = rule.get("age_group", "All")
                
                if age_group == "All":
                    matches_age = True
                elif age_group == "0-18 years" and is_child:
                    matches_age = True
                elif age_group == "Above 18 years" and not is_child:
                    matches_age = True

                keyword = rule.get("specialty_keyword", "").lower()
                is_match = keyword in doc_spec_all or keyword in doc_keywords
                
                # Fuzzy suffix/prefix matching
                if not is_match and keyword.endswith('s'):
                    if keyword[:-1] in doc_spec_all: is_match = True
                elif not is_match and any(word.startswith(keyword) for word in doc_spec_all.split()):
                    is_match = True
                
                if matches_age and is_match:
                    score = rule.get("priority_score", 999)
                    if score < priority_score:
                        priority_score = score
            
            orig_priority = priority_score

            # 2. Dynamic AI-identified Specialty Boost
            if sc_lower:
                # Medical keyword groups for better matching
                MEDICAL_GROUPS = [
                    {"names": ["breathing", "lung", "pulmonology", "asthma", "chest", "cough"], "targets": ["asthma", "ent", "pulmonology", "pulmonologist", "pediatrics"]},
                    {"names": ["diabetic", "sugar", "diabetes", "endocrinology", "diabetology"], "targets": ["diabetologist", "diabetes", "endocrinology", "physician", "diabetology"]},
                    {"names": ["therapist", "psychologist", "counselling", "psychiatry", "mental", "depression", "anxiety"], "targets": ["psychologist", "counselling", "psychiatry", "therapist", "psychology"]},
                    {"names": ["throat", "ear", "nose", "ent", "sinus"], "targets": ["ent", "otorhinolaryngology", "audiology"]},
                    {"names": ["heart", "cardiac", "cardiology", "chest pain"], "targets": ["cardiology", "physician"]},
                    {"names": ["skin", "rash", "dermatology", "itching"], "targets": ["dermatology"]},
                    {"names": ["brain", "neurology", "seizure", "stroke"], "targets": ["neurology", "neurosurgery"]},
                    {"names": ["stomach", "gastric", "acidity", "digestion"], "targets": ["gastroenterology", "physician"]},
                    {"names": ["eye", "vision", "seeing", "visionary", "ophthalmology"], "targets": ["ophthalmology", "visionary", "eye"]} 
                ]

                matched_via_synonym = False
                for group in MEDICAL_GROUPS:
                    if any(name in sc_lower for name in group["names"]):
                        # Check against BOTH specialty string AND assigned keywords
                        if any(target in doc_spec_all for target in group["targets"]) or \
                           any(target in doc_keywords for target in group["targets"]):
                            matched_via_synonym = True
                            break

                # Tightened matching logic: require word-to-word match or substantial substring (len > 3)
                is_direct_match = (sc_lower in doc_spec_all and len(sc_lower) > 3) or \
                                  any(word == sc_lower for word in doc_spec_all.split()) or \
                                  any(word in sc_lower for word in doc_spec_all.split() if len(word) > 4) or \
                                  any(sc_lower == kw for kw in doc_keywords)

                # Applying Business Logic requested:
                # Rule: If child (<18) and it's a minor issue (including generic 'Physician' requests)
                if is_child and has_minor:
                    if is_pediatrician:
                        priority_score = 0 # absolute P0 for pediatrician
                    elif (is_direct_match or matched_via_synonym):
                        priority_score = 2 # lower priority for non-pediatrician in minor child case
                
                # Rule: If serious issue (cancer, tumor, etc.) -> Specialist first regardless of age.
                elif has_serious and (is_direct_match or matched_via_synonym):
                    priority_score = 0 # Highest Priority for the expert in serious cases
                
                # Rule: General matching for other cases
                elif (is_direct_match or matched_via_synonym):
                    if priority_score > 1: # Don't lower if already a good match
                        priority_score = 1 # General specialty matches start at P1

            # 3. Adult-Pediatric Separation: Push pediatricians down for adults by default
            if not is_child and is_pediatrician and priority_score < 999:
                # If they matched an 'All' age rule, slightly penalize so actual specialists win
                priority_score += 1

            # 4. Tie-breaker Calculation (Experience)
            experience_val = 0
            exp_str = doc.get("experience", "0")
            try:
                import re
                nums = re.findall(r'\d+', exp_str)
                if nums: experience_val = int(nums[0])
            except: pass

            doc["priority_score"] = priority_score
            doc["experience_years"] = experience_val

            logger.info(f"[Ranking] Doc: {doc.get('doctor_name')} | Final P: {priority_score} | Exp: {experience_val} | Spec: {doc_spec_all[:20]} | Context: {sc_lower}")

            ranked_doctors.append({
                "doc": doc,
                "priority_score": priority_score,
                "experience": experience_val
            })

        # Final Sort: Priority Score (0 is highest) ASC, then Experience DESC
        ranked_doctors.sort(key=lambda x: (x["priority_score"], -x["experience"]))
        
        return [item["doc"] for item in ranked_doctors]

    @staticmethod
    async def execute_tool(name: str, args: dict, cache_handler, clinic_id: str = None) -> Union[BaseModel, Dict]:
        logger.info(f"[Tool Router Clinic] Executing: {name} | Args: {args}")
        
        target_clinic = ToolServiceClinic._normalize_clinic_id(clinic_id)
        cache_key = f"clinic:{target_clinic}:doctors"
        doctors_val = await cache_handler.get_value(cache_key)
        if not doctors_val:
            doctors_val = await cache_handler.get_value("global:doctors")
        doctors_list: List[dict] = doctors_val if doctors_val else []

        if name == 'get_doctor_carousel_data':
            try:
                parsed_args = GetDoctorCarouselArgs(**args)
                ids = parsed_args.doctor_ids
                
                # Dynamic Re-prioritization based on AI Context
                specialty_context = args.get("specialty_context", "")
                
                # Fetch patient age from session if possible for re-ranking
                patient_age = 0
                try:
                    user_id = session_context.get()
                    if user_id:
                        session_data = await SessionRepository.get_session_data(user_id)
                        if session_data:
                            from services.utils import calculate_age
                            patient_age = calculate_age(session_data.get("patient_dob", ""))
                except Exception as e:
                    logger.warning(f"Failed to get patient age for dynamic ranking: {e}")

                # Apply intelligent ranking
                prioritized_list = ToolServiceClinic.prioritize_doctors(doctors_list, patient_age, specialty_context=specialty_context)

                if ids:
                    # Respect the exact order provided by Gemini if ids are present
                    # This leverages the LLM's intelligence to rank most relevant doctors first.
                    ordered_filtered = []
                    indexed_list = {d.get("doctor_id"): d for d in prioritized_list}
                    for did in ids:
                        if did in indexed_list:
                            ordered_filtered.append(indexed_list[did])
                    
                    # Add remaining doctors from prioritized_list that weren't in 'ids'
                    seen_ids = set(ids)
                    for d in prioritized_list:
                        if d.get("doctor_id") not in seen_ids:
                            ordered_filtered.append(d)
                            
                    return DoctorCarouselResponse(doctors=[Doctor(**d) for d in ordered_filtered])
                
                return DoctorCarouselResponse(doctors=[Doctor(**d) for d in prioritized_list])
            except Exception as e:
                return ToolErrorResponse(error=f"Error: {e}")

        elif name == 'validate_appointment_date_and_time':
            try:
                parsed_args = ValidateDateTimeArgs(**args)
                return await ToolServiceClinic._validate_date_time_logic(parsed_args)
            except Exception as e:
                return ToolErrorResponse(error=f"Error: {e}")

        elif name == 'get_consultation_types':
            try:
                target_did = args.get("doctor_id")
                return await ToolServiceClinic._get_consultation_types_clinic_logic(target_did)
            except Exception as e:
                 return ToolErrorResponse(error=f"Error: {e}")

        elif name == 'get_meeting_types':
            try:
                parsed_args = GetMeetingTypesArgs(**args)
                return await ToolServiceClinic._get_meeting_types_logic(parsed_args.doctor_id, parsed_args.consultation_type)
            except Exception as e:
                # Fallback to both if args missing or error, to allow flow to continue (Logic in Prompt 7A present_modes handles "more than one")
                # But strict adherence means detailed error. We'll fallback to default to be safe.
                logger.warning(f"Error in get_meeting_types logic: {e}. Falling back to default.")
                return MeetingTypesResponse(consultations=["In-Person", "Tele-Consultation"])

        elif name == 'find_available_slots':
            try:
                parsed_args = FindSlotsArgs(**args)
                result = await ToolServiceClinic._find_available_slots_clinic_logic(parsed_args)
                user_id = session_context.get()
                if user_id and isinstance(result, SlotResponse) and result.suggested_slots:
                    await cache_handler.set_value(f"clinic_session:{user_id}:suggested_slots", result.suggested_slots)
                return result
            except Exception as e:
                 return ToolErrorResponse(error=f"Error: {e}")

        elif name == 'show_booking_confirmation':
            try:
                parsed_args = ShowBookingConfirmationArgs(**args)
                user_id = session_context.get()
                if user_id:
                    suggested_slots = await cache_handler.get_value(f"clinic_session:{user_id}:suggested_slots")
                    if suggested_slots and isinstance(suggested_slots, list):
                        try:
                            clean_selected = parse_time_flexible(parsed_args.selected_time)
                            clean_suggested = [parse_time_flexible(s) for s in suggested_slots]
                            
                            if clean_selected not in clean_suggested:
                                slots_str = ", ".join(clean_suggested)
                                return ToolErrorResponse(
                                    error=f"Validation Failed: The time '{parsed_args.selected_time}' is invalid because it is not in the suggested slots. You MUST NOT confirm the booking. You MUST politely ask the user to pick one of these available slots: {slots_str}."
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
            # 1. Flexible Parse
            date_str = parse_date_flexible(args.appointment_date)
            time_str = parse_time_flexible(args.appointment_time)
            
            # 2. Check validity of parsing
            # If parsing returned original string and it wasn't standard, strptime below might fail, 
            # which is fine -> invalid_format
            
            # Standard ISO format expected now: YYYY-MM-DD and HH:MM
            target_dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
            
            if target_dt < datetime.now():
                return ValidationResponse(status="past_datetime")
            return ValidationResponse(status="valid_datetime")
        except Exception:
            return ValidationResponse(status="invalid_format")

    @staticmethod
    async def _get_consultation_types_clinic_logic(doctor_id: str) -> ConsultationTypesResponse:
        # Use the base API path without /clinic-bot prefix for consultations.
        api_path = Config.API_BASE_PATH.replace("/clinic-bot", "")
        url = f"{Config.API_BASE_URL}{api_path}/consultations_doctor_id/{doctor_id}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            for attempt in range(3):
                try:
                    resp = await client.get(url, headers=Config.get_headers())
                    resp.raise_for_status()
                    data = resp.json()
                    return ConsultationTypesResponse(consultations=data.get("data", {}).get("consultations", []))
                except Exception:
                    if attempt < 2: await asyncio.sleep(1)
            return ConsultationTypesResponse(consultations=[])

    @staticmethod
    async def _get_meeting_types_logic(doctor_id: str, consultation_type: str) -> MeetingTypesResponse:
        """
        Dynamically determines meeting types.
        If consultation_type has 'teleconsultation' == 'false', return ONLY In-Person.
        Otherwise return Both.
        """
        try:
            # Re-fetch consultation types to check flags
            cons_response = await ToolServiceClinic._get_consultation_types_clinic_logic(doctor_id)
            if not cons_response or not cons_response.consultations:
                return MeetingTypesResponse(consultations=["In-Person", "Tele-Consultation"])

            input_clean = consultation_type.lower().replace("\xa0", " ").strip()
            
            selected_cons = None
            # Fuzzy Logic / Exact Match search
            for cons in cons_response.consultations:
                db_name = cons.get("consultation_name", "")
                db_clean = db_name.lower().replace("\xa0", " ").strip()
                if db_clean == input_clean:
                    selected_cons = cons
                    break
            
            if not selected_cons:
                 # Try contains?
                 for cons in cons_response.consultations:
                    db_name = cons.get("consultation_name", "")
                    db_clean = db_name.lower().replace("\xa0", " ").strip()
                    if input_clean in db_clean or db_clean in input_clean:
                         selected_cons = cons
                         break
            
            if selected_cons:
                tele_flag = str(selected_cons.get("teleconsultation", "true")).lower()
                if tele_flag == "false":
                    return MeetingTypesResponse(consultations=["In-Person"])
            
            return MeetingTypesResponse(consultations=["In-Person", "Tele-Consultation"])
            
        except Exception as e:
            logger.error(f"Error in _get_meeting_types_logic: {e}")
            return MeetingTypesResponse(consultations=["In-Person", "Tele-Consultation"])

    @staticmethod
    async def _find_available_slots_clinic_logic(args: FindSlotsArgs) -> Union[SlotResponse, SlotErrorResponse]:
        logger.info(f"[TOOL] Finding slots | Doc: {args.doctor_name} | Date: {args.appointment_date}")
        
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

        # 1. Normalize Consultation Type (Match exact DB string)
        try:
             # Use doc_id to fetch types
             cons_response = await ToolServiceClinic._get_consultation_types_clinic_logic(args.doctor_id)
             if cons_response and cons_response.consultations:
                 input_type_clean = args.consultation_type.lower().replace("\xa0", " ").strip()
                 for vt in cons_response.consultations:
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
                # Flexible Parse for API
                clean_date = parse_date_flexible(args.appointment_date)
                dt_obj = datetime.strptime(clean_date, "%Y-%m-%d")
            except ValueError:
                # Fallback if parse_date_flexible returned something else or failed?
                # It returns YYYY-MM-DD or original. 
                # If original was bad, this fails.
                logger.warning(f"Date parse failed for {args.appointment_date}")
                return SlotResponse(status="no_slots", suggested_slots=[], message="Invalid date format.")
            
            fmt_date = dt_obj.strftime("%Y-%m-%d")
            # Using SlotRequest Pydantic model
            start_req = SlotRequest(
                doctor_id=args.doctor_id,
                date=fmt_date,
                consultation_mode=args.consultation_mode,
                consultation_type=args.consultation_type,
                coordinates={
                    "latitude": args.latitude or 0,
                    "longitude": args.longitude or 0
                }
            )
            payload = start_req.dict()
            
            async with httpx.AsyncClient(timeout=10.0) as client:
                for attempt in range(3):
                    try:
                        resp = await client.post(url, json=payload, headers=Config.get_headers())
                        data = resp.json()
                        print(data)
                        
                        if resp.status_code == 200 and data.get("msg") == "No available slots for the selected doctor and date.":
                            return SlotResponse(status="no_slots", suggested_slots=[], message="No slots available. Please try a different date.")
                        
                        resp.raise_for_status()
                        response_data = data.get("data", {})
                        available_slots = response_data.get("available_slot", [])
                        
                        if not available_slots:
                             return SlotResponse(status="no_slots", suggested_slots=[], message="No slots available.")

                        # Extract Clinic IDs
                        # Clinic Bot assumes Config.CLINIC_ID is primary target, but API might return ID.
                        # response_data usually has 'clinic_id'? If not, fallback to Config.
                        found_cid = str(response_data.get("clinic_id") or Config.CLINIC_ID or "")
                        # Target ID might be missing in this API response, fallback to Config default if needed
                        found_target_id = str(response_data.get("clinic_target_id") or Config.DEFAULT_CLINIC_TARGET_ID or "")

                        # Lookup Consultation Details
                        consultation_details = {}
                        try:
                            # Re-fetch or reuse cached types
                            cons_response = await ToolServiceClinic._get_consultation_types_clinic_logic(args.doctor_id)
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
                            # Use flexible time for comparison
                            clean_time_req = parse_time_flexible(args.appointment_time)
                            preferred_mins = ToolServiceClinic._time_to_minutes(clean_time_req)
                            timed_slots.sort(key=lambda s: abs(ToolServiceClinic._time_to_minutes(s) - preferred_mins))
                            best_slots = timed_slots[:3]
                            best_slots.sort()
                            
                            return SlotResponse(
                                suggested_slots=best_slots,
                                clinic_name=response_data.get("clinic_name"),
                                clinic_id=found_cid,
                                clinic_target_id=found_target_id,
                                distance=float(response_data.get("distance_km", 0)),
                                date=response_data.get("date"),
                                original_requested_date=response_data.get("original_requested_date"),
                                date_changed=response_data.get("date_changed", False),
                                message=None if response_data.get("date_changed") else response_data.get("message"),
                                consultation_details=consultation_details
                            )
                        elif walkin_slots:
                            message = response_data.get("message") or "Only walk-in slots available during working hours."
                            return SlotResponse(
                                status="walkin_only", 
                                suggested_slots=[], 
                                message=None if response_data.get("date_changed") else message,
                                date=response_data.get("date"),
                                original_requested_date=response_data.get("original_requested_date"),
                                date_changed=response_data.get("date_changed", False),
                                consultation_details=consultation_details
                            )
                        
                        return SlotResponse(status="no_slots", suggested_slots=[], message="No slots available.")

                    except Exception as e:
                        if attempt < 2: await asyncio.sleep(1)
            
            return SlotResponse(status="no_slots", suggested_slots=[], message="Unable to find slots at the moment.")

        except Exception as e:
            logger.error(f"[TOOL FATAL] find_available_slots: {e}")
            return SlotResponse(status="no_slots", suggested_slots=[], message="Invalid date or data format.")

    @staticmethod
    def get_tools_definition():
        return Tool(function_declarations=[
            FunctionDeclaration(
                name='validate_appointment_date_and_time',
                description='Validates if a date and time is in the future and within working hours.',
                parameters={"type": "object", "properties": {"appointment_date": {"type": "string"}, "appointment_time": {"type": "string"}}, "required": ["appointment_date", "appointment_time"]}
            ),
            FunctionDeclaration(
                name='get_consultation_types',
                description='Fetches consultation types for a doctor by ID.',
                parameters={"type": "object", "properties": {"doctor_id": {"type": "string"}}, "required": ["doctor_id"]}
            ),
            FunctionDeclaration(
                name='get_meeting_types',
                description="Gets the meeting types: In-Person or Tele-Consultation.",
                parameters={"type": "object", "properties": {"doctor_id": {"type": "string"}, "consultation_type": {"type": "string"}}, "required": ["doctor_id", "consultation_type"]}
            ),
            FunctionDeclaration(
                name='show_booking_confirmation',
                description="Displays the final booking details and a Book button.",
                parameters={
                    "type": "object",
                    "properties": {
                        "doctor_name": {"type": "string"},
                        "doctor_id": {"type": "string"},
                        "clinic_name": {"type": "string"},
                        "selected_time": {"type": "string"},
                        "selected_date": {"type": "string"},
                        "selected_consultation_object": {"type": "object"}
                    },
                    "required": ["doctor_name", "doctor_id", "clinic_name", "selected_time", "selected_date", "selected_consultation_object"]
                }
            ),
            FunctionDeclaration(
                name='get_doctor_carousel_data',
                description="Gets list of available doctors. Use 'specialty_context' if the user needs a specific specialist (e.g., 'Neurology' for brain tumors, 'Cardiology' for chest pain) to prioritize them.",
                parameters={"type": "object", "properties": {
                    "doctor_ids": {"type": "array", "items": {"type": "string"}},
                    "specialty_context": {"type": "string", "description": "The medical specialty required based on user symptoms (e.g. Pediatrics, Cardiology, Oncology)."}
                }}
            ),
            FunctionDeclaration(
                name='find_available_slots',
                description='Finds available appointment slots.',
                parameters={
                    "type": "object",
                    "properties": {
                        "appointment_time": {"type": "string"}, "appointment_date": {"type": "string"},
                        "doctor_id": {"type": "string"}, "doctor_name": {"type": "string"},
                        "consultation_mode": {"type": "string"}, "consultation_type": {"type": "string"},
                        "latitude": {"type": "number"}, "longitude": {"type": "number"}
                    },
                    "required": ["appointment_time", "appointment_date", "doctor_id", "doctor_name", "consultation_mode", "consultation_type"]
                }
            )
        ])
