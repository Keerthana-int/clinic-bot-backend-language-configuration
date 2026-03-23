import os
from google import genai
from infrastructure.config import Config

def get_vertex_client():
    """Initializes and returns a Vertex AI client using project credentials."""
    return genai.Client(
        vertexai=True,
        project=Config.GOOGLE_CLOUD_PROJECT,
        location=Config.GOOGLE_CLOUD_LOCATION
    )
