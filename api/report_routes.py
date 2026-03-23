from fastapi import APIRouter, UploadFile, File, HTTPException
from services.report_service import ReportService
from infrastructure.logger import logger
import json

router = APIRouter()

@router.post("/reports/analyze")
async def analyze_report(file: UploadFile = File(...)):
    """
    Endpoint to upload and analyze a medical report.
    Returns extracted abnormal findings as JSON.
    """
    try:
        logger.info(f"Analyzing report: {file.filename} ({file.content_type})")
        
        # Read file
        file_bytes = await file.read()
        
        # Validate mime type (basic check, could be expanded)
        if file.content_type not in ["application/pdf", "image/jpeg", "image/png", "image/jpg"]:
             # logging warning but proceeding as Gemini handles many types, but let's be safe
             logger.warning(f"Report Analysis receiving {file.content_type}, proceeding...")

        # Process
        analysis_json_str = await ReportService.process_report_file(file_bytes, file.content_type)
        
        # Parse result to ensure it's valid JSON before returning
        try:
            analysis_data = json.loads(analysis_json_str)
        except json.JSONDecodeError:
            logger.error("Failed to parse Gemini response as JSON")
            raise HTTPException(status_code=500, detail="Failed to parse analysis results")
            
        return {
            "status": "success",
            "filename": file.filename,
            "analysis": analysis_data
        }

    except Exception as e:
        logger.error(f"Report Analysis Endpoint Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
