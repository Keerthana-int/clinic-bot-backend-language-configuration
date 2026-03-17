import asyncio
from fastapi import APIRouter
from services.upload_service import UploadService

router = APIRouter()

@router.post("/cleanup-sessions")
async def cleanup_sessions_endpoint():
    """
    Triggers a scan of the backend cache to retry failed session uploads.
    Called by frontend on startup/refresh.
    """
    # Run in background to not block the UI
    current_task = asyncio.create_task(UploadService.process_failed_uploads())
    return {"status": "cleanup_initiated"}
