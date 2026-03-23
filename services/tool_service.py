import asyncio
import httpx
import json
from typing import List, Dict, Any, Union
from datetime import datetime
from google.genai.types import FunctionDeclaration, Tool
from infrastructure.logger import logger
from infrastructure.config import Config
from domain.models import (
    ToolErrorResponse
)
from pydantic import BaseModel, Field
from services.utils import calculate_age_details
import os

class GetVaccinationQuestionsArgs(BaseModel):
    patient_dob: str = Field(..., description="The date of birth of the patient (YYYY-MM-DD).")

class ToolService:


    @staticmethod
    async def execute_tool(name: str, args: dict, cache_handler, clinic_id: str = None, prompt_service=None) -> Union[BaseModel, Dict]:
        """
        Routes tool calls from Gemini.
        Returns Pydantic Models.
        """
        logger.info(f"[Tool Router] Executing tool: {name} | Args: {args} | ClinicID: {clinic_id}")
        
        logger.info(f"[Tool Router] Executing tool: {name} | Args: {args} | ClinicID: {clinic_id}")


        # --- PromptService Tools ---
        if name == 'end_consultation' and prompt_service:
            val = prompt_service.end_consultation()
            return {"status": "Consultation Ended", "message": val}
        
        if name == 'enable_upload_mode':
            if prompt_service:
                val = prompt_service.enable_upload_mode()
                return {"status": "Upload Panel Enabled", "message": val}
            return await ToolService.enable_upload_mode(args, cache_handler, clinic_id, prompt_service)

        # --- Standard Tools ---
        if name == 'get_vaccination_questions':
            try:
                parsed_args = GetVaccinationQuestionsArgs(**args)
                return await ToolService._get_vaccination_questions_logic(parsed_args.patient_dob)
            except Exception as e:
                return ToolErrorResponse(error=f"Invalid arguments for get_vaccination_questions: {e}")

        logger.warning(f"[Tool Router] Unknown tool: {name}")
        return ToolErrorResponse(error=f"Tool '{name}' not implemented.")






    @staticmethod
    async def enable_upload_mode(args: dict, cache_handler, clinic_id: str, prompt_service=None):
        """
        Enables upload mode on the frontend (turns off mic).
        """
        return {"status": "upload_mode_enabled", "message": "Microphone disabled for file upload."}

    @staticmethod
    async def _get_vaccination_questions_logic(patient_dob: str) -> Dict[str, Any]:
        """Determines the correct vaccination milestone and returns associated questions."""
        age_details = calculate_age_details(patient_dob)
        if not age_details:
            return {"error": "Invalid DOB format"}

        # Load vaccination questions
        current_dir = os.path.dirname(os.path.abspath(__file__))
        json_path = os.path.join(os.path.dirname(current_dir), "domain", "vaccination_questions.json")
        
        try:
            with open(json_path, "r") as f:
                vaccine_data = json.load(f)
        except Exception as e:
            logger.error(f"Failed to load vaccination_questions.json: {e}")
            return {"error": "Could not load vaccine data"}

        days = age_details["days"]
        weeks = age_details["weeks"]
        months = age_details["months"]
        years = age_details["years"]

        # Mapping logic: find the closest or exact milestone
        # We'll use a precise matching strategy based on common vaccine schedules
        milestone_key = None

        if days <= 21: # Up to 3 weeks, check 15 days
            milestone_key = "15 days"
        elif weeks <= 8: # Up to 8 weeks, check 6 weeks
            milestone_key = "6 weeks"
        elif weeks <= 11: # Up to 11 weeks, check 10 weeks
            milestone_key = "10 weeks"
        elif weeks <= 18: # Up to 18 weeks, check 12 weeks
            milestone_key = "12 weeks"
        elif months <= 6:
            milestone_key = "6 months"
        elif months <= 8:
            milestone_key = "7 months"
        elif months <= 10:
            milestone_key = "9 months"
        elif months <= 13:
            milestone_key = "12 months"
        elif months <= 16:
            milestone_key = "15 months"
        elif months <= 19:
            milestone_key = "18 months"
        elif months <= 22:
            milestone_key = "20 months"
        elif months <= 27:
            milestone_key = "24 months"
        elif months <= 33:
            milestone_key = "30 months"
        elif months <= 39:
            milestone_key = "36 months"
        elif months <= 45:
            milestone_key = "42 months"
        elif months <= 51:
            milestone_key = "48 months"
        elif months <= 57:
            milestone_key = "54 months"
        elif months <= 63:
            milestone_key = "60 months"
        elif months <= 69:
            milestone_key = "66 months"
        elif months <= 84: # Up to 7 years
            milestone_key = "72 months"
        elif years <= 10:
            milestone_key = "10 years"
        elif years <= 13:
            milestone_key = "11 years"
        else:
            milestone_key = "16 years"

        questions = vaccine_data.get(milestone_key, [])
        return {
            "milestone": milestone_key,
            "questions": questions,
            "age_summary": f"{years}y {months % 12}m {weeks % 4}w {days % 7}d"
        }

    @staticmethod
    def get_tools_definition(mode: str = "pre-consultation"):
        """Gemini Function Declaration Schema."""
        
        return Tool(function_declarations=[

            FunctionDeclaration(
                name='end_consultation',
                description='Ends the consultation session when all necessary information has been gathered.',
                parameters={"type": "object", "properties": {}}
            ),


            FunctionDeclaration(
                name='enable_upload_mode',
                description='Enables upload mode on the frontend by turning off the microphone.',
                parameters={"type": "object", "properties": {}}
            ),
            FunctionDeclaration(
                name='get_vaccination_questions',
                description='Fetches specific clinical questions for a child based on their age milestone for a vaccination visit.',
                parameters={
                    "type": "object",
                    "properties": {
                        "patient_dob": {"type": "string", "description": "Patient's date of birth in YYYY-MM-DD format."}
                    },
                    "required": ["patient_dob"]
                }
            )
        ])
    @staticmethod
    def _normalize_clinic_id(clinic_id: str) -> str:
        """Helper to ensure clinic_id has CID_ prefix."""
        if not clinic_id:
            return Config.CLINIC_ID
        if not str(clinic_id).startswith("CID_"):
            return f"CID_{clinic_id}"
        return str(clinic_id)
