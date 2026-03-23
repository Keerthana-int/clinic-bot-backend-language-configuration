from fastapi import APIRouter
from infrastructure.config import Config

router = APIRouter()

@router.get("/")
async def root():
    return {"status": "Running", "service": Config.APP_NAME}

@router.get("/clinic-info")
async def get_clinic_info():
    return {"clinic_name": Config.CLINIC_NAME}
