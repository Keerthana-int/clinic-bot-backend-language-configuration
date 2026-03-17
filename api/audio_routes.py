import os
import hashlib
import numpy as np
import soundfile as sf
import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, RedirectResponse, Response, JSONResponse

from infrastructure.logger import logger
from infrastructure.config import Config
from domain.models import AudioPromptRequest
from services.audio_service import AudioService

router = APIRouter()

@router.post("/get-audio-prompt")
async def get_audio_prompt(request: AudioPromptRequest):
    if request.is_intent:
        logger.info(f"Audio Request Intent: '{request.text}'")
        
        # Dynamic S3 URL Extraction
        # We now ONLY support S3 URLs for intents
        if request.text in Config.INTENT_AUDIO_KEYS:
            url = await AudioService.get_s3_audio_url(request.text, request.language)
            if url:
                return JSONResponse(content={"url": url})
            
        logger.warning(f"S3 URL not found for intent '{request.text}'")
        raise HTTPException(status_code=404, detail=f"Audio URL not found {request.text},{request.language},{url}")

    # If it's not an intent (or 'hello' logic if it was used here, but strictly we are removing static gen)
    # The previous code handled non-intent text generation. 
    # If the user wants ONLY S3 URLs, dynamic generation (TTS) usually implies returning a file or bytes.
    # If we assume 'only s3 url thing', we might strictly disable local TTS generation too.
    # I will comment it out or remove it based on "only s3 url thing".
    # Safest is to remove the local file response path.
    
    raise HTTPException(status_code=400, detail="Only Intent-based S3 Audio is supported.")

