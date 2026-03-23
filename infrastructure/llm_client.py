import os
from google import genai
from infrastructure.config import Config
from infrastructure.logger import logger

# Initialize Gemini Client
client = None

if Config.GOOGLE_CLOUD_PROJECT:
    if Config.GOOGLE_APPLICATION_CREDENTIALS:
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = Config.GOOGLE_APPLICATION_CREDENTIALS
    
    logger.info(f"Initializing Gemini Client with Vertex AI (Project: {Config.GOOGLE_CLOUD_PROJECT}, Loc: {Config.GOOGLE_CLOUD_LOCATION})")
    client = genai.Client(
        vertexai=True,
        project=Config.GOOGLE_CLOUD_PROJECT,
        location=Config.GOOGLE_CLOUD_LOCATION
    )
else:
    logger.info("Initializing Gemini Client with Standard API Key")
    client = genai.Client(api_key=Config.GEMINI_API_KEY)
