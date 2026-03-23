import os
import asyncio
import hashlib
import warnings
import httpx
import librosa
import soundfile as sf
import numpy as np
from google import genai
from google.genai import types

from infrastructure.logger import logger
from infrastructure.config import Config
from domain.models import Language

CACHE_DIR = "cache"
os.makedirs(CACHE_DIR, exist_ok=True)


warnings.filterwarnings("ignore", category=UserWarning)

from infrastructure.llm_client import client

class AudioService:

    @staticmethod
    async def get_s3_audio_url(intent: str, language: str = "english") -> str:
        if intent not in Config.INTENT_AUDIO_KEYS:
            return None
        
        language = Language.normalize(language)
        intent_keys = Config.INTENT_AUDIO_KEYS[intent]
        
        audio_key = intent_keys.get(language)
        if not audio_key:
             # Fallback to english if specific language key not found
             audio_key = intent_keys.get("english")
             
        if not audio_key:
            return None

        logger.info(f"[AudioService] Found Key for Intent '{intent}' Lang '{language}': {audio_key}")
        
        try:
            base_url = Config.AIMR_BOOKING_URL
            if not base_url:
                logger.error("[AudioService] AIMR_BOOKING_URL is not set!")
                return None
                
            api_url = f"{base_url}/files/core/audio/{audio_key}"
            
            async with httpx.AsyncClient() as client:
                for attempt in range(3):
                    try:
                        response = await client.get(
                            api_url, 
                            headers=Config.get_headers() if Config.API_AUTH_TOKEN else {},
                            timeout=5.0
                        )
                        if response.status_code == 200:
                            data = response.json()
                            signed_url = data.get('data', {}).get('signed_url')
                            if signed_url:
                                logger.info(f"[AudioService] Fetched S3 URL for '{intent}'")
                                return signed_url
                            else:
                                logger.error(f"[AudioService] Signed URL missing for key: {audio_key}. Response: {data}")
                                # Don't retry if key missing in 200 OK, unlikely to change
                                break 
                        else:
                            logger.warning(f"[AudioService] Attempt {attempt+1} failed. Status: {response.status_code}.")
                    except httpx.TimeoutException:
                         logger.warning(f"[AudioService] Timeout attempt {attempt+1} for {intent}.")
                    except Exception as req_err:
                        logger.warning(f"[AudioService] Request error attempt {attempt+1}: {req_err}")
                    
                    if attempt < 2:
                        await asyncio.sleep(0.5) # Short backoff

            logger.error(f"[AudioService] Failed to fetch S3 URL for {intent} after 3 attempts.")
        except Exception as e:
            logger.error(f"[AudioService] Error fetching S3 URL: {e} ({type(e).__name__})")
            
        return None

    @staticmethod
    def normalize_language_code(language: str) -> str:
        return Language.normalize(language)

    # Removed static audio methods (S3 Only)

    @staticmethod
    async def generate_audio_bytes(text: str, language: str = "en") -> bytes:
        logger.info(f"[Audio Gen] Requested TTS for: '{text[:50]}...' in '{language}'")
        if language and language.lower() not in ["en", "english", "skip_check"]:
            try:
                translation_prompt = f"Translate to {language}. Output ONLY translated text:\n\n{text}"
                resp = await client.aio.models.generate_content(model=Config.MODEL_NAME, contents=translation_prompt)
                if resp.text: 
                    text = resp.text.strip()
                    logger.info(f"[Audio Gen] Translated text: '{text[:50]}...'")
            except Exception as e: 
                logger.warning(f"[Audio Gen] Translation failed: {e}")

        audio_data_buffer = bytearray()
        try:
            sys_instr = "you are a professional text-to-speech engine. Tone: Friendly, Indian Accent, Medium pace."
            async with client.aio.live.connect(
                model=Config.MODEL_NAME,
                config=types.LiveConnectConfig(
                    response_modalities=["AUDIO"],
                    system_instruction=sys_instr,
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Zephyr"))
                    ) if language.lower() not in ["en", "english"] else types.SpeechConfig(
                        voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Zephyr")),
                        language_code="en-IN"
                    )
                )
            ) as session:
                await session.send_client_content(turns=[{"role": "user", "parts": [{"text": text}]}], turn_complete=True)
                async for event in session.receive():
                    if event.server_content and event.server_content.model_turn:
                        for part in event.server_content.model_turn.parts:
                            if part.inline_data and part.inline_data.mime_type.startswith("audio/"):
                                audio_data_buffer.extend(part.inline_data.data)
                    if event.server_content and event.server_content.turn_complete:
                        break
            return bytes(audio_data_buffer)
        except Exception as e:
            logger.error(f"generate_audio_bytes failed: {e}")
            return b""
