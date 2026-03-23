import asyncio
import os
import io
import json
import base64
from google import genai
from google.genai import types
from infrastructure.config import Config
from infrastructure.logger import logger
from services.tool_service import ToolService
import tenacity
from tenacity import (
    retry,
    stop_after_attempt,
    wait_random_exponential,
    retry_if_exception,
    AsyncRetrying
)

from google.oauth2 import service_account
from infrastructure.vertex_client import get_vertex_client

# Initialize Client (Shared)
client = get_vertex_client()

import queue
from google.cloud import speech
from google.cloud import texttospeech

# Language Mapping (BCP-47)
LANGUAGE_TO_BCP47 = {
    "English": "en-IN",
    "Hindi": "hi-IN",
    "Kannada": "kn-IN",
    "Tamil": "ta-IN",
    "Telugu": "te-IN",
    "Malayalam": "ml-IN",
    "Marathi": "mr-IN",
    "Bengali": "bn-IN",
    "Odia": "or-IN",
    "Assamese": "as-IN",
    "Gujarati": "gu-IN",
    "Nepali": "ne-NP",
    "Sinhala": "si-LK",
    "Swahili": "sw-TZ", # or sw-KE
    "Arabic": "ar-SA", # or ar-AE, etc.
    "French": "fr-FR",
    "Spanish": "es-ES"
}

# Voice Mapping (Language Code -> Voice Name)
LANGUAGE_TO_VOICE = {
    "en-IN": "en-IN-Chirp3-HD-Zephyr", # User preference
    "hi-IN": "hi-IN-Chirp3-HD-Zephyr",        # Neural2 for Hindi
    "kn-IN": "kn-IN-Chirp3-HD-Zephyr",       # Kannada
    "ta-IN": "ta-IN-Chirp3-HD-Zephyr",       # Tamil
    "te-IN": "te-IN-Chirp3-HD-Zephyr",       # Telugu
    "ml-IN": "ml-IN-Chirp3-HD-Zephyr",       # Malayalam
    "mr-IN": "mr-IN-Chirp3-HD-Zephyr",       # Marathi
    "bn-IN": "bn-IN-Chirp3-HD-Zephyr",       # Bengali
    "gu-IN": "gu-IN-Chirp3-HD-Zephyr",       # Gujarati
    "or-IN": "hi-IN-Chirp3-HD-Zephyr",       # Odia (fallback to Hindi Chirp3)
    "as-IN": "bn-IN-Chirp3-HD-Zephyr",       # Assamese (fallback to Bengali Chirp3)
    # Fallbacks for others
    "ne-NP": "hi-IN-Chirp3-HD-Zephyr",       # Nepali (fallback to Hindi Chirp3)
    "si-LK": "si-LK-Chirp3-HD-Zephyr",
    "sw-TZ": "sw-TZ-Chirp3-HD-Zephyr",
    "ar-SA": "ar-XA-Chirp3-HD-Zephyr",      # Arabic (XA is common region code)
    "fr-FR": "fr-FR-Chirp3-HD-Zephyr",
    "es-ES": "es-ES-Chirp3-HD-Zephyr"
}

from google.cloud.speech_v2 import SpeechAsyncClient
from google.cloud.speech_v2.types import (
    StreamingRecognizeRequest, 
    StreamingRecognitionConfig, 
    StreamingRecognitionFeatures,
    RecognitionConfig,
    Recognizer,
    AutoDetectDecodingConfig,
    ExplicitDecodingConfig,
    StreamingRecognizeResponse,
)


class GeminiSTT:
    """
    Dedicated Speech-to-Text Component using Google Cloud Speech-to-Text V2.
    Uses 'chirp_3' model via wildcard recognizer in 'us' location.
    """
    def __init__(self):
        # Load STT Specific Credentials
        self.credentials = service_account.Credentials.from_service_account_file(Config.GOOGLE_CREDENTIALS_PATH)
        self.project_id = Config.GOOGLE_CLOUD_PROJECT
        self.location = "us" # Explicitly use 'us' multi-region for Chirp 3 support
        
        # Determine Client Options for Regional Endpoint
        client_options = None
        if self.location != "global":
            api_endpoint = f"{self.location}-speech.googleapis.com"
            client_options = {"api_endpoint": api_endpoint}
            
        self.client = SpeechAsyncClient(credentials=self.credentials, client_options=client_options)
        
        # Use wildcard recognizer to specify model inline
        # Fix: Ensure location is correct in path (it was accidentally 'globals' in previous manual edit if any)
        self.recognizer_path = f"projects/{self.project_id}/locations/{self.location}/recognizers/_"
        
        logger.info(f"[STT] Initialized V2 Client. Project: {self.project_id}, Location: {self.location}, Endpoint: {api_endpoint if client_options else 'default'}")
        logger.info(f"[STT] Recognizer Path: {self.recognizer_path}")

    async def stream_transcribe(self, audio_generator, language: str = "English", stt_model: str = None, language_codes_str: str = None):
        """
        Streams audio to Google Cloud STT V2 using 'chirp_3' or specified model.
        """
        language_code = LANGUAGE_TO_BCP47.get(language, "en-IN")
        
        target_model = stt_model if stt_model and stt_model != "default" else "chirp_3"
        
        # Default: Use the specific language code (Strict/Normal Mode)
        target_language_codes = [language_code]
        
        if language_codes_str:
            if language_codes_str.lower() == "auto":
                 target_language_codes = ["auto"]
            elif language_codes_str.lower() == "normal":
                 target_language_codes = [language_code]
            else:
                 # Parse CSV for specific multiple languages
                 target_language_codes = [c.strip() for c in language_codes_str.split(',') if c.strip()]
        
        
        recognition_config = RecognitionConfig(
            # auto_decoding_config=AutoDetectDecodingConfig(),
            explicit_decoding_config=ExplicitDecodingConfig(
                encoding="LINEAR16",
                sample_rate_hertz=16000,
                audio_channel_count=1
            ),
            language_codes=target_language_codes,
            model=target_model, 
        )


        streaming_config = StreamingRecognitionConfig(
            config=recognition_config,
            streaming_features=StreamingRecognitionFeatures(
                enable_voice_activity_events=True,
                interim_results=True,
                voice_activity_timeout={
                    "speech_end_timeout": {"seconds": 4},
                    "speech_start_timeout": {"seconds": Config.SPEECH_START_TIMEOUT}
                },
            )
        )

        async def request_generator():
            # 1. Initial Config Request
            yield StreamingRecognizeRequest(
                recognizer=self.recognizer_path,
                streaming_config=streaming_config
            )
            
            # 2. Audio Chunks
            async for chunk in audio_generator:
                if chunk and len(chunk) > 0:
                    yield StreamingRecognizeRequest(audio=chunk)
                
        try:
            # Robust Retry Logic for 429/Resource Exhaustion
            async for attempt in AsyncRetrying(
                wait=wait_random_exponential(min=1, max=10),
                stop=stop_after_attempt(3),
                retry=retry_if_exception(lambda e: "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)),
                reraise=True
            ):
                with attempt:
                    stream = await self.client.streaming_recognize(requests=request_generator())
            
            speech_detected = False
            async for response in stream:
                # Backend VAD: Check for Speech Activity Events
                if (response.speech_event_type == StreamingRecognizeResponse.SpeechEventType.SPEECH_ACTIVITY_BEGIN):
                    speech_detected = True
                    logger.info("[STT] Speech Activity BEGIN detected.")
                    yield {"vad_signal": "start"}

                if response.speech_event_type == StreamingRecognizeResponse.SpeechEventType.SPEECH_ACTIVITY_END:
                    logger.info("[STT] Backend VAD hint: Speech Stop event received.")
                    yield {"vad_hint": "speech_stopped"}

                if response.results:
                    for result in response.results:
                        if result.alternatives:
                             speech_detected = True # Transcript implies speech
                             yield {
                                "text": result.alternatives[0].transcript,
                                "is_final": result.is_final
                            }
            
            
            if not speech_detected:
                 # If stream closes clean without any speech detected, it's likely a Speech Start Timeout
                 logger.info(f"[STT] Stream closed without speech. Assuming Speech Start Timeout.")
                 yield {"vad_signal": "timeout"}
                             
                            
        except Exception as e:
            error_str = str(e)
            
            if "499" in error_str or "cancelled" in error_str.lower():
                logger.info(f"[STT] Stream closed by client (499/Cancelled). This is expected if Frontend stopped recording.")
            elif "OUT_OF_RANGE" in error_str or "speech_start_timeout" in error_str.lower() or "deadline" in error_str.lower() or "SystemError" in str(type(e).__name__): 
                 # Timeout can sometimes manifest as generic errors or DeadlineExceeded
                 logger.info(f"[STT] Speech Start Timeout triggered (Detected via {type(e).__name__}).")
                 yield {"vad_signal": "timeout"}
            else:
                logger.error(f"[STT] V2 Error: {e}")
                yield {"error": str(e)}

class GeminiTTS:
    """
    Dedicated Text-to-Speech Component using Google Cloud TTS.
    Uses Streaming API for low latency.
    """
    def __init__(self):
        self.stt_credentials = service_account.Credentials.from_service_account_file(Config.GOOGLE_CREDENTIALS_PATH)
        self.client = texttospeech.TextToSpeechAsyncClient(credentials=self.stt_credentials)

    async def stream_tts(self, text_generator, language: str = "English", voice_quality: str = None):
        """
        Receives text chunks, streams them to Google Cloud TTS, and yields audio bytes.
        """
        language_code = LANGUAGE_TO_BCP47.get(language, "en-IN")
        
        # Resolve Base Voice (handles fallback like Odia -> Hindi)
        base_voice = LANGUAGE_TO_VOICE.get(language_code, f"{language_code}-Standard-A")
        
        # Apply Gender and Cost (Chirp3 vs Wavenet) logic
        # Default to Config, but override if voice_quality is provided
        is_high_cost = getattr(Config, 'HIGH_COST_VOICE', True)
        
        if voice_quality:
            if voice_quality.lower() == "low-cost":
                is_high_cost = False
            elif voice_quality.lower() == "high-cost":
                is_high_cost = True
        
        gender = getattr(Config, 'VOICE_GENDER', "Female")
        gender = getattr(Config, 'VOICE_GENDER', "Female")
        
        # Extract the language prefix from the base voice (e.g., "hi-IN" from "hi-IN-Chirp3...")
        voice_lang_prefix = language_code
        if "-" in base_voice:
            parts = base_voice.split("-")
            if len(parts) >= 2:
                voice_lang_prefix = f"{parts[0]}-{parts[1]}"
            
        # Determine the target voice name
        if is_high_cost:
            # For high cost, we use Chirp3
            if "Chirp3" in base_voice:
                if gender == "Male":
                    voice_name = base_voice.replace("Zephyr", "Iapetus")
                else:
                    voice_name = base_voice.replace("Iapetus", "Zephyr")
            else:
                # Construct Chirp3 voice for the language prefix
                suffix = "Chirp3-HD-Zephyr" if gender == "Female" else "Chirp3-HD-Iapetus"
                voice_name = f"{voice_lang_prefix}-{suffix}"
        else:
            # For low cost, we use Wavenet
            # Wavenet mapping: B/D are usually male, A/C usually female (varies by language but B is reliable Male)
            suffix = "Wavenet-A" if gender == "Female" else "Wavenet-B"
            voice_name = f"{voice_lang_prefix}-{suffix}"

        # The language code sent to the API must match the language of the voice name
        requested_voice_language = voice_lang_prefix
             
        # Special check for Arabic region if needed, but dict handles most.
        
        ssml_gender = texttospeech.SsmlVoiceGender.MALE if gender == "Male" else texttospeech.SsmlVoiceGender.FEMALE
        voice = texttospeech.VoiceSelectionParams(
            language_code=requested_voice_language,
            name=voice_name,
            ssml_gender=ssml_gender
        )
        audio_config = texttospeech.AudioConfig(
            audio_encoding=texttospeech.AudioEncoding.LINEAR16,
            sample_rate_hertz=24000 
        )
        streaming_config = texttospeech.StreamingSynthesizeConfig(
            voice=voice
        )

        async def request_generator():
            # 1. Yield Config Request
            yield texttospeech.StreamingSynthesizeRequest(streaming_config=streaming_config)
            
            # 2. Yield Text Requests
            async for text_chunk in text_generator:
                if not text_chunk.strip():
                    continue
                yield texttospeech.StreamingSynthesizeRequest(input=texttospeech.StreamingSynthesisInput(text=text_chunk))

        try:
            # Check if streaming is supported (only Chirp3 HD)
            if "Chirp3" in voice_name:
                async for attempt in AsyncRetrying(
                    wait=wait_random_exponential(min=1, max=10),
                    stop=stop_after_attempt(3),
                    retry=retry_if_exception(lambda e: "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)),
                    reraise=True
                ):
                    with attempt:
                        responses = await self.client.streaming_synthesize(
                            requests=request_generator()
                        )
                async for response in responses:
                    if response.audio_content:
                        yield response.audio_content
            else:

                # Fallback for Wavenet/Standard: Synthesize PER CHUNK (Sentence) to reduce latency
                logger.info(f"[TTS] Using standard synthesis per-chunk for: {voice_name}")
                async for text_chunk in text_generator:
                    if text_chunk == "<<TurnComplete>>":
                        break
                    
                    if not text_chunk.strip(): 
                        continue

                    # Synthesize immediately
                    try:
                        async for attempt in AsyncRetrying(
                            wait=wait_random_exponential(min=1, max=5),
                            stop=stop_after_attempt(3),
                            retry=retry_if_exception(lambda e: "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)),
                            reraise=True
                        ):
                            with attempt:
                                response = await self.client.synthesize_speech(
                                    request=texttospeech.SynthesizeSpeechRequest(
                                        input=texttospeech.SynthesisInput(text=text_chunk),
                                        voice=voice,
                                        audio_config=audio_config
                                    )
                                )
                        if response.audio_content:
                            yield response.audio_content
                    except Exception as e:
                        logger.error(f"[TTS] Wavenet Chunk Error: {e}")

        except Exception as e:
            logger.error(f"[TTS] Synthesis Error: {e}")

class GeminiLLM:
    """
    Dedicated LLM Component using standard Generate Content (Stream).
    Handles Tools and Reasoning.
    """
    def __init__(self, system_instruction: str, tools: list = None, history: list = None, model_name: str = None, clinic_id: str = None):
        self.model = model_name if model_name else Config.MODEL_NAME
        self.clinic_id = clinic_id
        

        self.system_instruction = system_instruction
        self.tools = tools or []
        # Maintain chat history manually if needed, or use a chat session object
        # For simplicity, we'll start a new chat session for the context
        self.chat = client.aio.chats.create(
            model=self.model,
            config=types.GenerateContentConfig(
                system_instruction=self.system_instruction,
                tools=self.tools,
                response_modalities=["TEXT"]
            ),
            history=history or []
        )

    async def generate_response(self, user_text: str, cache_handler, prompt_service=None):
        """
        Sends text to LLM, handles tool calls loops, and yields text chunks.
        """
        logger.info(f"[GeminiLLM] generate_response called with: '{user_text}'")
        try:
            # Initial input
            current_input = user_text
            
            while True:
                # Send message and get stream
                # Error Handling & Retry Logic (Powered by Tenacity)
                try:
                    async for attempt in AsyncRetrying(
                        wait=wait_random_exponential(min=1, max=10),
                        stop=stop_after_attempt(3),
                        retry=retry_if_exception(lambda e: "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)),
                        reraise=True
                    ):
                        with attempt:
                            # 1. Initiate Stream
                            stream = await self.chat.send_message_stream(current_input)
                            
                            # 2. Process Stream
                            tool_call_found = False
                            function_responses = []
                            has_yielded = False # Track if we successfully yielded anything in THIS stream session

                            async for chunk in stream:
                                if chunk.candidates and chunk.candidates[0].content.parts:
                                    for part in chunk.candidates[0].content.parts:
                                        
                                        if part.function_call:
                                            tool_call_found = True
                                            fc = part.function_call
                                            tool_name = fc.name
                                            args = fc.args
                                            logger.info(f"[LLM] Tool Call: {tool_name} {args}")
                                            
                                            # Execute Tool
                                            result_tool = await ToolService.execute_tool(tool_name, args, cache_handler, clinic_id=self.clinic_id, prompt_service=prompt_service)
                                            
                                            # Yield tool info for UI handling
                                            yield {
                                                "type": "tool_executed", 
                                                "name": tool_name, 
                                                "id": "unknown", 
                                                "args": args, 
                                                "result": result_tool
                                            }

                                            if tool_name == 'end_consultation':
                                                logger.info("[GeminiLLM] end_consultation detected. Stopping LLM generation.")
                                                return
                                            has_yielded = True

                                            # Feed result back to LLM
                                            llm_response_payload = result_tool.dict() if hasattr(result_tool, 'dict') else result_tool
                                            
                                            # Construct FunctionResponse
                                            function_response_args = {
                                                "name": tool_name,
                                                "response": llm_response_payload
                                            }
                                            if hasattr(fc, 'id') and fc.id:
                                                function_response_args["id"] = fc.id
                                            
                                            response_part = types.Part(
                                                function_response=types.FunctionResponse(**function_response_args)
                                            )
                                            function_responses.append(response_part)
                                            logger.info(f"[GeminiLLM] Prepared function response for {tool_name}")
                                        
                                        elif part.text:
                                            # logger.debug(f"[GeminiLLM] Text Chunk Received: '{part.text}'")
                                            yield {"type": "text", "content": part.text}
                                            has_yielded = True
                                        
                                    # Check usage metadata
                                    if chunk.usage_metadata:
                                         yield {
                                             "type": "usage",
                                             "data": chunk.usage_metadata
                                         }
                                         has_yielded = True

                            # If we complete the stream without error, break the retry loop
                            break 

                except Exception as e:
                    # If we reach here, tenacity has given up or the error was not retryable
                    # Note: If has_yielded was True, retrying might be risky, but AsyncRetrying above 
                    # will retry the ENTIRE block (send_message_stream + async for) if an exception occurs. 
                    # This is what we want for 429s.
                    logger.error(f"[LLM] Generation (Stream) Session Failed: {e}")
                    raise e

                # If tool calls occurred, loop again with the results
                if tool_call_found and function_responses:
                    current_input = function_responses
                    logger.info("[GeminiLLM] Sending tool responses back to model...")
                    continue
                else:
                    # No tool calls, or stream finished naturally
                    break
                            
        except Exception as e:
            logger.error(f"[LLM] Generation Error: {e}")
            yield {"type": "error", "content": str(e)}
