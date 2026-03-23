from pydantic import BaseModel, Field
from typing import Optional, Dict, Any, List, Union
from enum import Enum
from infrastructure.config import Config

# --- Existing API Requests ---
class BookingRequest(BaseModel):
    doctor_id: str
    selected_date: str
    selected_time: str
    selected_consultation_object: Dict[str, Any]
    patient_form_data: Dict[str, Any]
    user_id: Optional[str] = None
    clinic_id: Optional[str] = None
    clinic_target_id: Optional[str] = None
    clinic_name: Optional[str] = None
    clinic_phone_number: Optional[str] = None

class PatientLookupRequest(BaseModel):
    phone_number: str

class ClinicDetailsRequest(BaseModel):
    clinic_id: str

class DoctorDetailsRequest(BaseModel):
    doctor_id: str

class AudioPromptRequest(BaseModel):
    text: str
    language: str = "en"
    is_intent: bool = False

class SlotRequest(BaseModel):
    doctor_id: str
    date: str
    consultation_mode: str
    consultation_type: str
    coordinates: Dict[str, float]

class DoctorSlotsRequest(BaseModel):
    doctor_id: str
    date: str
    consultation_type: str

class ExternalBookingPayload(BaseModel):
    mobile_number: Optional[str] = None
    clinic_target_id: int
    clinic_id: int
    clinic_name: str
    time_slot: str
    time_slot_name: str
    booking_date: str
    user_id: str
    source: Any
    first_name: str
    last_name: str
    dob: Optional[str] = None
    gender: str
    address: str
    type: str
    clinic_phone_number: Optional[str] = None
    terms: str
    visit_reason: Optional[str] = None
    visit_firsttime: str
    reminder: int
    slot_duration: Optional[int] = None
    procedures_target_id: Optional[str] = None
    patient_queue_status: str
    consultation_type: Optional[str] = "in-person"
    doctor_name: Optional[str] = None
    status: str = "1"

# --- Core Domain Models ---

class Language(str, Enum):
    ENGLISH = "english"
    HINDI = "hindi"
    KANNADA = "kannada"
    TAMIL = "tamil"
    TELUGU = "telugu"
    MALAYALAM = "malayalam"
    MARATHI = "marathi"
    BENGALI = "bengali"
    GUJARATI = "gujarati"
    NEPALI = "nepali"
    SINHALA = "sinhala"
    ARABIC = "arabic"
    SWAHILI = "swahili"
    ODIA = "odia"
    ASSAMESE = "assamese"
    FRENCH = "french"
    SPANISH = "spanish"
    AMHARIC = "amharic"
    KONKANI = "konkani"
    URDU = "urdu"
    DHIVEHI = "dhivehi"
    NIGERIAN_PIDGIN = "nigerian pidgin"

    @classmethod
    def normalize(cls, code: str) -> str:
        lang_key = code.strip().lower() if code else "english"
        
        # Mapping from code to full name
        code_map = {
            "en": "english", "hi": "hindi", "kn": "kannada", "ta": "tamil",
            "te": "telugu", "ml": "malayalam", "mr": "marathi", "bn": "bengali",
            "gu": "gujarati", "ne": "nepali", "si": "sinhala", "ar": "arabic",
            "sw": "swahili", "or": "odia", "as": "assamese", "fr": "french", 
            "sp": "spanish", "am": "amharic", "kok": "konkani", "ur": "urdu", "dv": "dhivehi", "pcm": "nigerian pidgin"
        }
        
        # Check if map has it
        if lang_key in code_map:
            return code_map[lang_key]
            
        return lang_key

class ConsultationType(BaseModel):
    id: int
    name: str
    teleconsultation: Optional[str] = "false"

class Clinic(BaseModel):
    clinic_id: int
    clinic_name: str
    location: Optional[str] = None
    consultation_types: List[ConsultationType] = []

class Doctor(BaseModel):
    doctor_id: str
    name: str 
    speciality: Optional[str] = None
    experience: Optional[str] = None
    clinics: List[Clinic] = []
    profile_image: Optional[str] = None
    doctor_link: Optional[str] = None
    availability: Optional[str] = None
    speciality_category: Optional[str] = None
    doctor_photo: Optional[str] = None # Alias for profile_image
    doctor_speciality: Optional[str] = None # Alias for speciality
    doctor_name: Optional[str] = None # For backward compatibility alias

class ConsultationMode(BaseModel):
    mode: str  # "In-Person" or "Tele-Consultation"

class Coordinates(BaseModel):
    latitude: float
    longitude: float

# --- Tool Argument Models ---

class ValidateDateTimeArgs(BaseModel):
    appointment_date: str
    appointment_time: str

class FindSlotsArgs(BaseModel):
    appointment_time: str
    appointment_date: str
    doctor_id: str
    doctor_name: str
    consultation_mode: str
    consultation_type: str
    clinic_id: Optional[str] = None
    clinic_name: Optional[str] = None # Added for filtering using name
    latitude: Optional[float] = None
    longitude: Optional[float] = None

class ShowBookingConfirmationArgs(BaseModel):
    doctor_name: str
    doctor_id: str
    clinic_name: str
    selected_time: str
    selected_date: str
    selected_consultation_object: Dict[str, Any]

class GetDoctorCarouselArgs(BaseModel):
    doctor_ids: Optional[List[str]] = []

class GetConsultationTypesArgs(BaseModel):
    doctor_id: str
    clinic_id: str

class GetClinicsArgs(BaseModel):
    doctor_id: str

class GetMeetingTypesArgs(BaseModel):
    doctor_id: str
    consultation_type: str

# --- Tool Response Models ---

class DoctorCarouselResponse(BaseModel):
    doctors: List[Doctor]

class ValidationResponse(BaseModel):
    status: str

class ClinicOptionsResponse(BaseModel):
    clinics: List[Clinic]

class ConsultationTypesResponse(BaseModel):
    consultations: List[Dict[str, Any]] 

class MeetingTypesResponse(BaseModel):
    consultations: List[str]

class SlotResponse(BaseModel):
    status: str = "slots_displayed"
    suggested_slots: List[str]
    clinic_name: Optional[str] = None
    clinic_id: Optional[str] = None
    clinic_target_id: Optional[str] = None
    distance: Optional[float] = None
    message: Optional[str] = None 
    consultation_details: Optional[Dict[str, Any]] = None
    date: Optional[str] = None
    original_requested_date: Optional[str] = None
    date_changed: bool = False

class SlotErrorResponse(BaseModel):
    error: str

class BookingConfirmationResponse(BaseModel):
    status: str
    summary: ShowBookingConfirmationArgs

class ToolErrorResponse(BaseModel):
    error: str

# --- UI Component Models ---

class DoctorUIModel(BaseModel):
    doctor_name: str
    Doctor_Speciality: Optional[str] = None # Matching frontend expected keys
    Availability: Optional[str] = None
    doctor_photo: Optional[str] = None
    doctor_link: Optional[str] = None
    doctor_id: str
    Experience: Optional[str] = None

class SlotCard(BaseModel):
    doctor_name: Optional[str] = None
    doctor_id: Optional[str] = None
    clinic_name: Optional[str] = None
    clinic_id: Optional[str] = None
    clinic_target_id: Optional[str] = None
    distance_km: Optional[float] = None
    best_available_slot: str
    cost: str
    date: Optional[str] = None
    consultation_id: Optional[str] = None
    procedure_duration: Optional[int] = None
    consultation_name: Optional[str] = None

class BookingConfirmationUIModel(BaseModel):
    doctorName: str
    doctorId: str
    clinicName: str
    time: str
    date: str
    consultationObject: Dict[str, Any]

# --- Session & Internal Models ---


class RetryState(BaseModel):
    first_run: bool = True
    last_msg: Optional[Dict[str, Any]] = None
    force_suppress_audio: bool = False
    booking_confirmed: bool = False

    def strip(self): return ""

class TokenDetail(BaseModel):
    modality: str
    tokenCount: int

class TurnStats(BaseModel):
    prompt: int
    response: int
    total: int
    cost_inr: float
    promptTokensDetails: List[TokenDetail]
    responseTokensDetails: List[TokenDetail]
    
class SessionTotals(BaseModel):
    total_prompt_tokens: int = 0
    total_response_tokens: int = 0
    total_tokens: int = 0
    total_cost_inr: float = 0.0
    
class ToolUsed(BaseModel):
    tool_name: str
    tool_id: Optional[str] = None
    arguments: Dict[str, Any]

class ToolFunctionCall(BaseModel):
    name: str
    tool_output: Dict[str, Any]

class ToolResult(BaseModel):
    tool_name: str
    tool_id: Optional[str] = None
    output: Dict[str, Any]

class ToolInfo(BaseModel):
    tool_used: List[ToolUsed] = []
    tool_function_call: List[ToolFunctionCall] = []
    tool_result: List[ToolResult] = []
    
class UsageMetadata(BaseModel):
    turn_status: TurnStats = {}
    session_cumulative: SessionTotals = {}
    
class SessionLogEntry(BaseModel):
    timestamp: str
    event_type: str
    role: str
    text: str = ""
    tool_details: Optional[ToolInfo] = {}
    metadata: Optional[UsageMetadata] = {}
    
class SessionData(BaseModel):
    session_id: str
    clinic_id: Optional[str] = None
    doctor_id: Optional[str] = None
    bot_mode: Optional[str] = None # "clinic" or "doctor"
    clinic_name: Optional[str] = None
    clinic_number: Optional[str] = None
    patient_name: Optional[str] = None
    patient_dob: Optional[str] = None
    patient_gender: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    created_at: str
    history: List[SessionLogEntry] = []
    ended_at: Optional[str] = None
    doctor_name: Optional[str] = None
    mobile_number: Optional[str] = None

class UsagePayload(BaseModel):
    turn_complete: Optional[bool] = False
    interrupted: Optional[bool] = False
    usageMetadata: UsageMetadata

class WebSocketMessage(BaseModel):
    mime_type: str
    role: Optional[str] = None
    data: Any # Can be string (b64), dict (json), etc.
    turn_complete: Optional[bool] = None
    interrupted: Optional[bool] = None
    usageMetadata: Optional[UsageMetadata] = None
    intent: Optional[str] = None
    language: Optional[str] = None

class PricingRates(float, Enum):
    INPUT_TEXT = 0.5 * Config.USD_TO_INR_RATE
    INPUT_AUDIO = 3.0 * Config.USD_TO_INR_RATE
    OUTPUT_TEXT = 2.0 * Config.USD_TO_INR_RATE
    OUTPUT_AUDIO = 12.0 * Config.USD_TO_INR_RATE
