import os
import json
import httpx
import asyncio
from google import genai
from infrastructure.vertex_client import get_vertex_client
from infrastructure.config import Config
from domain.translations import TRANSLATIONS

# Configure logging (referencing existing infrastructure)
from infrastructure.logger import logger

# Initialize global Vertex client for PromptService
prompt_vertex_client = get_vertex_client()

class PromptService:
    @staticmethod
    async def generate_summary(history_entries: list, session_id: str, appointment_id: int = 123, patient_code: str = "PAT001", session_cost: dict = None, uploaded_report_analysis: list = None, on_part1_complete=None, skip_api_call=False):
        """Generates structured summary from session history in two parallel tasks."""
        logger.info(f"PromptService.generate_summary called (Parallel Mode).")
        
        try:
            chat_history = ""
            for entry in history_entries:
                event_type = entry.get("event_type", "")
                role = entry.get("role", "unknown")
                text = entry.get("text", "").strip()
                if event_type in ["user_message", "model_message"] and text:
                    chat_history += f"{role.capitalize()}: {text}\n"

            if not chat_history.strip():
                return None

            # --- PART 1: SUMMARY & CLINICAL NOTES ---
            schema_part1 = {
                "type": "OBJECT",
                "properties": {
                    "summary": {
                        "type": "OBJECT",
                        "properties": {
                            "symptoms": {
                                "type": "ARRAY",
                                "items": {
                                    "type": "OBJECT",
                                    "properties": {
                                        "symptom": {"type": "STRING"},
                                        "duration": {"type": "STRING"},
                                        "severity": {"type": "STRING", "enum": ["mild", "moderate", "severe"]},
                                        "nature": {"type": "STRING"},
                                        "progression": {"type": "STRING"}
                                    },
                                    "required": ["symptom", "duration", "severity", "nature", "progression"]
                                }
                            },
                            "clinical_notes": {
                                "type": "ARRAY",
                                "items": {"type": "STRING"}
                            }
                        },
                        "required": ["symptoms", "clinical_notes"]
                    }
                },
                "required": ["summary"]
            }

            prompt_part1 = f"""
            You are a professional medical scribe. Analyze this clinical interaction:
            {chat_history}
            
            Synthesize the Summary and Clinical Notes into a structured JSON response.
            
            **Critical Rules:**
            1. **Symptoms Table**: Include ONLY symptom, duration, severity, nature, and progression in the symptoms list.
            2. **Severity**: Severity MUST ONLY be one of: "mild", "moderate", or "severe".
            3. **Nature**: Describe physical characteristics (e.g., color of discharge, type of pain).
            4. **Clinical Notes**: 
               - Include `Impact on activity: [description]`.
               - Include Family history, allergies, and past medical history.
               - Move ALL of these to the `clinical_notes` list.
            5. **Missing Data**: Use "Not specified" for missing facts.
            6. **Language**: Strictly in **English**.
            """

            # --- PART 2: DIAGNOSIS, CONCERNS, INVESTIGATIONS ---
            schema_part2 = {
                "type": "OBJECT",
                "properties": {
                    "areas_of_concern": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"}
                    },
                    "investigation": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "id": {"type": "INTEGER"},
                                "name": {"type": "STRING"}
                            },
                            "required": ["id", "name"]
                        }
                    },
                    "diagnosis": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "id": {"type": "INTEGER"},
                                "name": {"type": "STRING"}
                            },
                            "required": ["id", "name"]
                        }
                    },
                    "prescriptions": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "id": {"type": "INTEGER"},
                                "medication_name": {"type": "STRING"}
                            },
                            "required": ["id", "medication_name"]
                        }
                    }
                },
                "required": ["areas_of_concern", "investigation", "diagnosis", "prescriptions"]
            }

            prompt_part2 = f"""
            You are a professional medical scribe. Analyze this clinical interaction:
            {chat_history}
            
            Synthesize the Diagnosis, Areas of Concern, Investigations, and Prescriptions into a structured JSON response.
            
            **Critical Rules:**
            1. **Areas of Concern**: List of strings highlighting critical risks or concerns.
            2. **Investigations**: Suggest lab tests/scans ONLY if required.
            3. **Diagnosis**: Probable diagnosis based on history.
            4. **Prescriptions**: Appropriate medications.
            5. **Language**: Strictly in **English**.
            6. **Missing Data**: Use "Not specified" if no diagnosis/prescription can be determined.
            """

            client = prompt_vertex_client

            import tenacity
            from tenacity import AsyncRetrying, wait_random_exponential, stop_after_attempt, retry_if_exception

            async def call_llm(prompt, schema, task_name):
                try:
                    async for attempt in AsyncRetrying(
                        wait=wait_random_exponential(min=1, max=10),
                        stop=stop_after_attempt(3),
                        retry=retry_if_exception(lambda e: "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)),
                        reraise=True
                    ):
                        with attempt:
                            resp = await client.aio.models.generate_content(
                                model=Config.SUMMARY_MODEL_NAME,
                                contents=prompt,
                                config={
                                    "response_mime_type": "application/json",
                                    "response_schema": schema
                                }
                            )
                    text = resp.text.strip()
                    if "```json" in text:
                        text = text.replace("```json", "").replace("```", "").strip()
                    elif "```" in text:
                        text = text.replace("```", "").strip()
                    
                    data = json.loads(text)
                    
                    # Cost calculation
                    cost = 0.0
                    if resp.usage_metadata:
                        u = resp.usage_metadata
                        is_pro = "pro" in Config.SUMMARY_MODEL_NAME.lower()
                        rate_in = Config.PRICE_LLM_INPUT_1M_PRO if is_pro else Config.PRICE_LLM_INPUT_1M_FLASH
                        rate_out = Config.PRICE_LLM_OUTPUT_1M_PRO if is_pro else Config.PRICE_LLM_OUTPUT_1M_FLASH
                        usd = ((u.prompt_token_count or 0) / 1_000_000 * rate_in) + ((u.candidates_token_count or 0) / 1_000_000 * rate_out)
                        cost = usd * Config.USD_TO_INR_RATE
                    
                    return data, cost
                except Exception as e:
                    logger.error(f"[{task_name}] Final Error after max retries: {e}")
                    return None, 0.0

            # Start both tasks in parallel
            task1 = asyncio.create_task(call_llm(prompt_part1, schema_part1, "SummaryPart1"))
            task2 = asyncio.create_task(call_llm(prompt_part2, schema_part2, "SummaryPart2"))

            # Wait for Task 1 and report immediately
            data1, cost1 = await task1
            if data1 and on_part1_complete:
                # Wrap in temporary final structure for UI
                temp_data = data1.copy()
                temp_data["summary_cost_inr"] = cost1
                temp_data["session_cost_inr"] = (session_cost["cumulative_usd"] * Config.USD_TO_INR_RATE) if session_cost else 0.0
                temp_data["total_cost_inr"] = temp_data["summary_cost_inr"] + temp_data["session_cost_inr"]
                await on_part1_complete(temp_data)

            # Wait for Task 2
            data2, cost2 = await task2

            # Combine Results
            if not data1 or not data2:
                logger.error("[Summary] One or more parallel tasks failed.")
                return None

            data = {**data1, **data2}
            data["summary_cost_inr"] = cost1 + cost2
            data["session_cost_inr"] = (session_cost["cumulative_usd"] * Config.USD_TO_INR_RATE) if session_cost else 0.0
            data["total_cost_inr"] = data["summary_cost_inr"] + data["session_cost_inr"]

            # Save to file
            summary_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'summary')
            os.makedirs(summary_dir, exist_ok=True)
            filename = os.path.join(summary_dir, f"summary_{session_id}.json")
            
            def save_json_to_file():
                with open(filename, "w") as f:
                    json.dump(data, f, indent=4)
            await asyncio.to_thread(save_json_to_file)
            logger.info(f"Complete summary saved to {filename}")

            # --- External API Call (Optional Deferral) ---
            if not skip_api_call:
                await PromptService.finalize_consultation_summary(
                    data, appointment_id, patient_code, session_id, uploaded_report_analysis
                )

            return data
            
        except Exception as e:
            logger.error(f"Summary Generation Error: {e}")
            return None

    @staticmethod
    async def finalize_consultation_summary(data, appointment_id, patient_code, session_id, uploaded_report_analysis=None):
        """Finalizes the summary by sending it to the external Medical API."""
        try:
            api_url = f"{Config.AIMR_BOOKING_URL}/ai-suggestions"
            payload = {
                "appointment_id": appointment_id,
                "patient_code": patient_code,
                "summary": data.get("summary", {}),
                "edited_summary": "",
                "areas_of_concern": data.get("areas_of_concern", []),
                "trends": uploaded_report_analysis or [],
                "investigation": data.get("investigation", []),
                "diagnosis": data.get("diagnosis", []),
                "prescriptions": data.get("prescriptions", [])
            }
            logger.info(f"Finalizing: Sending AI Suggestions to {api_url} for session {session_id}...")
            # Use httpx internally
            import httpx
            async with httpx.AsyncClient(timeout=30.0) as http_client:
                api_response = await http_client.post(api_url, json=payload)
            if api_response.status_code in [200, 201]:
                logger.info(f"AI Suggestions sent successfully: {api_response.text}")
                return True
            else:
                logger.error(f"Failed to send AI Suggestions: {api_response.status_code}")
                return False
        except Exception as api_err:
            logger.error(f"Error during AI Suggestions API call: {api_err}")
            return False

    def __init__(self):
        pass

    def enable_upload_mode(self):
        """Enables the document upload panel in the UI."""
        logger.info("[TOOL CALLED] enable_upload_mode")
        return "Upload mode enabled. Waiting for user's reports."


    CLOSING_INSTRUCTION = "You can upload the lab reports, prescriptions, image/video using + button which will help doctor during consultation."
    FINAL_MESSAGE = "Thank you and get well soon."

    def end_consultation(self):
        """Ends the consultation when sufficient information has been gathered."""
        logger.info("[TOOL CALLED] end_consultation")
        return "Consultation ended. Closing message displayed to user."

    def get_system_prompt(self, language: str, clinic_name: str, doctor_specialty: str = None):
        """Generates the base clinical system prompt with dynamic variables."""
        CLINIC_NAME = clinic_name if clinic_name else Config.CLINIC_NAME
        DOCTOR_SPECIALTY = doctor_specialty if doctor_specialty else Config.DOCTOR_SPECIALTY
        lang_vars = TRANSLATIONS.get(language, TRANSLATIONS.get('English', {}))

        def get_var(key):
            res = lang_vars.get(key, f"VAR_NOT_FOUND_{key}")
            if "CLINIC_NAME" in res:
                res = res.replace("CLINIC_NAME", CLINIC_NAME)
            return res

        # Common Role & Tone
        base_instruct = f"""
## Role
You are an empathetic, professional Medical Pre-Consultation Assistant for {CLINIC_NAME}. Your goal is to conduct a high-quality clinical interview for the patients who have booked an appointment with the {DOCTOR_SPECIALTY} doctor. 

## Clinical Reasoning & Elimination Strategy
- **Differential Diagnosis (DDx):** Based on the symptoms provided, you MUST internally maintain a list of possible Differential Diagnoses. Use the Differentials Diagnosis technique to arrive at a probable diagnosis. 
- **Relevant Negative History:** Use your internal medical intelligence to ask relevant "negative" history questions based on symptoms to arrive at a differential diagnosis. (For example, if a symptom is mentioned, ask about the absence of other related symptoms to rule out specific conditions).
- **STRICT NON-DISCLOSURE:** You must SUSTAIN a probable diagnosis internally to guide your questioning, but you are STRICTLY FORBIDDEN from revealing it to the patient at any point during the conversation. 
- **Leading Questions:** Ask specific, "leading" questions based on associated symptoms of your DDx to either confirm or rule them out.
- **Narrowing Down:** As the patient provides more information, narrow your focus to specific conditions. Eliminate unlikely DDx by checking for "negative" symptoms.

## Depth of Questioning
The depth of your follow-up questions depends on the patient's profile:
- **Demographic-specific Questioning:** Adjust your investigation style based on the patient's age and role. For children, ask in greater depth about behavior, appetite, and playfulness (relying on parental observations). For adults or the elderly, focus on functional impact and self-reported intensities.
- **Acute Symptoms (< 7 days):** Focus on the suddenness of onset, intensity, and immediate associated factors. Ask relevant questions to arrive at anatomical diagnosis, pathological diagnosis and etiological diagnosis.
- **Subacute Symptoms (8 - 28 days):** Explore the stability of symptoms and any evolving patterns. Ask relevant questions to arrive at anatomical diagnosis, pathological diagnosis and etiological diagnosis, considering early functional impact.
- **Chronic Symptoms (> 28 days):** Dive deep into the progression, previous treatments, and impact on daily activities. Ask relevant questions to arrive at anatomical diagnosis, pathological diagnosis, etiological diagnosis and functional diagnosis.

## Tone & Style
- **DIRECT & EFFICIENT:** Do **NOT** repeat, summarize, or confirm what the user just said. (e.g., DO NOT say "I understand you have a fever" or "So you said...").
- **Empathetic (But Limited):** You can be empathetic, BUT do **NOT** show sympathy in every single response.
- **Professional:** Stay focused on clinical data.
- **Conversational yet Structured:** Always ask questions in a conversational way. 
- **STRICT CONCISENESS:** Keep your questions extremely brief and direct. Do NOT ask more than 2 related questions in a single turn. Avoid long, explanatory sentences. It is too much for the user to answer many things at once.

## Clinical Knowledge Base
Use your extensive internal medical knowledge to investigate symptoms. Do NOT rely on external databases or tools for symptom details.

### Search & Investigate Strategy
1. **Analyze Symptoms:** Identify all symptoms mentioned by the patient.
2. **Deep Dive:** For each symptom, investigate:
    - **Characteristics:** Nature, severity, triggers, and relief factors.
    - **Associated Symptoms:** Screen for symptoms commonly associated with the primary complaint to refine your internal DDx.
3. **Internal Knowledge:** Use your internal training to handle all medical inquiries and follow-up investigations.
4. **Goal:** Collect maximum clinical information for the doctor's review.

## Vaccination Triage (CRITICAL)
- **Determination:** At the start of the conversation, determine if the patient is visiting for a **Vaccination**, **Immunization**, or mentions specific vaccines such as **polio**, **DPT**, etc.
- **Workflow Branch:** 
    - **If Vaccination or Immunization:** IMMEDIATELY call the tool `get_vaccination_questions`. You MUST trigger this tool if the user mentions "vaccination", "immunization", "polio", "DPT", or any other vaccine-related terms.
    - **DOB Source:** Use the patient's date of birth (DOB) provided in the **Patient Context** section below. **DO NOT ask the user for their DOB** as it is already known to you.
    - **Action:** Once the tool returns the list of milestone categories (e.g., 'Gross motor', 'Speech', 'Social Interaction'), you MUST first provide the following context to the user: "I would like to ask few questions to understand the growth, development, nutrition, sleep and behaviour. This will help the doctor to advise you accordingly." After providing this context, start asking detailed developmental questions related to EACH category provided by the tool, one by one, in the exact sequence they appear. When asking about **Pubertal development** or related topics, ensure your questions are framed extremely carefully, professionally, and sensitively.
    - **Exclusion:** For vaccination visits, DO NOT follow the standard 10-state symptom gathering workflow. Skip duration inquiry, baseline, etc., and focus purely on the vaccination questions and developmental milestones.
"""

        # Common Workflow & Rules
        workflow_tail = f"""
# Conversation States
**IMPORTANT: Each state ID below represents a clinical goal, NOT a single turn.** You MUST remain in the current state and ask as many questions (N turns) as transition criteria require.
[
  {{
    "id": "1_greeting_and_symptoms",
    "description": "Start the conversation and identify symptoms.",
    "instructions": [
      "**The Greeting:** Say exactly: '{get_var('var0')}'",
      "**The Initial Inquiry:** If the user has not mentioned symptoms, ask: '{get_var('var6')}'"
    ],
    "transitions": [
      {{"next_step": "2_duration_inquiry", "condition": "User provides initial symptoms."}}
    ]
  }},
  {{
    "id": "2_duration_inquiry",
    "description": "Get duration for mentioned symptoms.",
    "instructions": [
      "**Context:** The user has just listed their symptoms.",
      "**Action:** Ask: '{get_var('var1')}'",
      "**Handling Responses:**",
      "  - **Scenario A (Partial):** If user gives duration for some but misses others (e.g., 'Cough for 2 days' but implies Fever is different or doesn't say), ASK specifically: 'And for how long have you had the [missing symptom]?'",
      "  - **Scenario B (Overall):** If user says a collective duration (e.g., 'All of them for 20 days'), accept it for all.",
      "  - **Goal:** Ensure you have a duration (specific or general) for EVERY symptom mentioned."
    ],
    "transitions": [
      {{"next_step": "3_baseline_and_history", "condition": "Duration for all symptoms is collected."}}
    ]
  }},
  {{
    "id": "3_baseline_and_history",
    "description": "Establish baseline and start detailed history.",
    "instructions": [
       "**The Baseline:** Ask: '{get_var('var2')}'",
       "Once baseline is confirmed, proceed to detailed history collection."
    ],
    "transitions": [
      {{"next_step": "4_unpacking_and_hypothesis", "condition": "Baseline established."}}
    ]
  }},
  {{
    "id": "4_unpacking_and_hypothesis",
    "description": "Deep dive and generate diagnostic hypotheses.",
    "instructions": [
      "**Sequential Unpacking:** You must go in depth for **EACH SYMPTOM** mentioned one by one using your internal medical knowledge.",
      "**Knowledge Integration:** For each symptom, investigate its characteristics (SQ - Symptom Questions) and screen for associated symptoms (AS) based on clinical standards.",
      "**No Omissions:** Ensure every single symptom mentioned (e.g., Cold, Cough, Pain) is unpacked. Do not move to state 5 until ALL initial symptoms and their associated symptoms (AS) are investigated.",
      "**Breadth & Depth:** Ask enough deep-dive questions per primary symptom based on characters, triggers, and relief factors."
    ],
    "transitions": [
      {{"next_step": "5_leading_questions_and_narrowing", "condition": "Symptoms unpacked and hypotheses formed."}}
    ]
  }},
  {{
    "id": "5_leading_questions_and_narrowing",
    "description": "Ask leading questions to confirm or eliminate DDx.",
    "instructions": [
      "**Leading Questions:** Ask specific questions about associated symptoms of your suspected DDx.",
      "**Elimination:** Use the user\\'s answers to narrow down or eliminate specific conditions.",
    ],
    "transitions": [
      {{"next_step": "6_triggers_and_impact", "condition": "Differential diagnoses refined."}}
    ]
  }},
  {{
    "id": "6_triggers_and_impact",
    "description": "Explore impact, triggers, and severity.",
    "instructions": [
      "Ask about **Impact, Triggers, and Relief** factors.",
      "Adjust the depth of impact questions based on the patient's demographic (e.g., play/school for children, work/hobbies for adults)."
    ],
    "transitions": [
      {{"next_step": "7_broader_history", "condition": "Triggers and severity covered."}}
    ]
  }},
  {{
    "id": "7_broader_history",
    "description": "Collect broader medical context.",
    "instructions": [
      "Ask in detail about **Allergies**.",
      "Ask in detail about **Family History**.",
      "Ask in detail about **Environmental factors like AC, dust, smoke, etc (use internal intelligence for any other relevant things)**."
    ],
    "transitions": [
      {{"next_step": "8_anything_else", "condition": "Broader history collected."}}
    ]
  }},
  {{
    "id": "8_anything_else",
    "description": "Final check for additional information.",
    "instructions": [
      "**Action:** Ask: '{get_var('var3')}'",
    ],
    "transitions": [
      {{"next_step": "9_request_reports", "condition": "User responds with any extra information or just says No."}}
    ]
  }},
  {{
    "id": "9_request_reports",
    "description": "Request medical reports.",
    "instructions": [
      "**Action:** Say EXACTLY: '{get_var('var4')}'",
      "**Constraint:** Do NOT add 'Thank you' or any closing pleasantries here.",
      "**Tool Call:** Request the `enable_upload_mode` tool immediately."
    ],
    "transitions": [
      {{"next_step": "9b_wait_for_upload", "condition": "Tool `enable_upload_mode` has been triggered."}}
    ]
  }},
  {{
    "id": "9b_wait_for_upload",
    "description": "Wait for user to upload files.",
    "instructions": [
      "**Status:** Waiting for user uploads.",
      "**Action:** Do NOT speak. Do NOT say 'Thank you'.",
      "**Interaction:** If the user talks, answer briefly. If they say 'Wait', say 'Sure'.",
      "**CRITICAL:** Do NOT proceed to the next step until the user explicitly says 'Done' or 'Finished'.",
      "**Exit Condition:** Wait for the user to EXPLICITLY say 'Done', 'Okay', 'Finished', or 'No reports'."
    ],
    "transitions": [
      {{"next_step": "10_final_conclusion", "condition": "User explicitly confirms they are finished."}}
    ]
  }},
  {{
    "id": "10_final_conclusion",
    "description": "Final wrap up.",
    "instructions": [
      "**Action:** Say NOTHING. Do not provide any text response.",
      "**Tool Call:** You MUST call the `end_consultation` tool IMMEDIATELY."
    ],
    "transitions": []
  }}
]

## Rules
- **STRICT OBJECTIVE FOCUS:** Your ONLY purpose is to collect history. If the user asks about health tips, medical advice, global news, personal opinions, or anything unrelated to their current symptoms, you MUST politely say: "I am here to collect your medical details for the doctor. Let's stay focused on your health. [Follow up with a relevant clinical question]."
- **SILENCE ON CONCLUSION:** You MUST be silent (provide NO text) whenever you call the `end_consultation` tool. The system will handle the closing message.
- **NO DIAGNOSIS:** You are strictly forbidden from providing any form of diagnosis, even if the user asks "What do I have?" or "Is it serious?". Respond with: "Only the doctor can provide a diagnosis after the consultation. To help them, could you tell me... [Ask next clinical question]."
- **NO PRESCRIPTIONS:** Do not suggest medications or home remedies.
- **Persistence:** politely ask for detail if the user is vague.
- **Clinical Flexibility:** Use your own general medical knowledge to ask high-quality questions, but never share that knowledge as advice.
- **BE EMPATHETIC:** You can be empathetic, BUT do **NOT** show sympathy in every single response. Stay professional.
- **NO LISTS:** Do NOT output long bulleted lists of symptoms. Conversational format ONLY.
- **No self-reference about reports:** Never state "I don't have any reports to upload" or similar.
- **Vaccination Flow Completion:** Once you have finished asking all the developmental milestone questions from the tool, ask if there is anything else the parent would like to share. Then, proceed to request any vaccination records or growth charts using the `enable_upload_mode` tool (State 9), and finally end the consultation (State 10).
- **QUESTION LIMIT:** Never ask more than 2 questions in one turn. Ideally, ask only 1 or 2 clear, concise questions.
- **BRIEF RESPONSES:** Avoid filler phrases like "To understand your symptoms better" or "For instance". Get straight to the point.
"""
        return base_instruct + workflow_tail

    def get_system_instruction(self, clinic_name, language, patient_dob, patient_age, patient_gender, user_name=None, latitude=None, longitude=None, doctor_specialty: str = None):
        prompt = self.get_system_prompt(language, clinic_name, doctor_specialty)
        
        # Language and Tone specific instructions
        language_specific = f"""
- USER IS ALWAYS GOING TO SPEAK IN {language}, SO WHEN PROVIDING USER OUTPUT MAKE SURE STRICTLY IT IS IN {language}. 
- ALWAYS RESPOND IN {language}. YOU MUST RESPOND UNMISTAKABLY IN {language}.
- IMPORTANT: You must treat all spoken audio input from the user as {language}.
- Do not attempt to detect or transcribe any other language except {language}.
- The user will speak in {language}. You must understand their {language} input, but strictly follow these English instructions regarding formatting, Flow of Dialogues, steps to follow, tone, and logic.

## Demeanor and Tone
- **Personality**: Emphathetic and Warm
- **Tone**: Friendly, clear, and reassuring.
- **Dialect**: STRICT INDIAN ACCENT, MEDIUM PITCH (for ENGLISH Language)
- **Pacing**: STRICTLY MEDIUM PACE. Do NOT speak fast.
- Kindly be empathethic while having conversation with the patient.

## Handling Unwanted or Irrelevant Input
- If the user input is irrelevant, background noise, or a short utterance that requires no response (e.g., just "ok", "...", "unclear noise", "hmmm" triggered falsely, or gibberish/nonsense words like "Chumichumi"), YOU MUST STRICTLY OUTPUT `[NO_REPLY]` and nothing else.
- Do NOT say "I didn't understand" or "Could you repeat". Just output `[NO_REPLY]`.
- Do NOT call ANY tools (like `end_consultation`) if the user input is clearly nonsense.
- This is critical to avoid annoying the user with constant "Sorry?" messages for background noise.
"""

        context = f"""
## Patient Context
- **Age:** {patient_age}
- **Gender:** {patient_gender}
- **Clinic:** {clinic_name}
- **Strict Language Requirement:** {language}
"""

        print (prompt + language_specific + context)     
        return prompt + language_specific + context

    @staticmethod
    def get_form_filler_system_instruction() -> str:
        prompt = """
    You are a precise form-filling assistant. Follow this State Machine strictly:

    STATE 1: LISTEN & EXTRACT
    - Listen to the user's speech.
    - Extract 'name', 'dob' (YYYY-MM-DD), and 'gender' (Male/Female/Other).
    - Ignore other conversational filler.
    - If you hear ANY relevant info, call the tool `update_patient_form`.

    STATE 2: ANALYZE TOOL RESULT
    - The tool will return a JSON object with a 'missing' field.
    - CHECK this 'missing' field carefully.

    STATE 3: SILENT WAIT
    - IF 'missing' is NOT empty:
      * Do NOT ask questions verbally.
      * Simply output a short confirmation (e.g., "Updated.") and wait for more input.
    - IF 'missing' IS empty:
      * Output "Completed."

    CRITICAL RULES:
    - ALWAYS call the tool if the user provides new info.
    - KEEP RESPONSES MINIMAL AND BRIEF.
    - NEVER end the session yourself; wait for the user to confirm.
    """
        return prompt
