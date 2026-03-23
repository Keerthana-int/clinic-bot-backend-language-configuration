from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from infrastructure.config import Config
from infrastructure.logger import logger
from infrastructure.database import cache_handler
# from services.tool_service import ToolService

# Import new routers
from api.chat_routes import router as chat_router
from api.booking_routes import router as booking_router
from api.audio_routes import router as audio_router
from api.upload_routes import router as upload_router
from api.tool_routes import router as tool_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handles startup and shutdown events with cache self-test."""
    logger.info(f"--- STARTUP: {Config.APP_NAME} ---")
    
    try:
        logger.info(f"--- Cache Type: {Config.CACHE_TYPE} ---")
        
        # 1. Test SET
        test_key = "startup_test_key"
        test_val = "startup_test_val"
        set_success = await cache_handler.set_value(test_key, test_val, ttl=10)
        if not set_success:
            logger.error("❌ Cache Startup Test Failed: SET operation failed.")
        
        # 2. Test GET
        get_val = await cache_handler.get_value(test_key)
        if get_val != test_val:
             logger.error(f"❌ Cache Startup Test Failed: GET mismatch. Expected '{test_val}', got '{get_val}'")
        else:
             logger.info("✅ Cache Startup Test: SET & GET verified.")

        # 3. Test CLEAR (Remove Key)
        del_success = await cache_handler.remove_key(test_key)
        exists_after_del = await cache_handler.verify_key(test_key)
        if not del_success or exists_after_del:
            logger.error("❌ Cache Startup Test Failed: DELETE operation failed.")
        else:
            logger.info("✅ Cache Startup Test: DELETE verified.")

        logger.info("--- Cache Connected & Verified ---")
        
        
        # 4. Initialize Audio Assets - REMOVED (S3 Only now)
        # from services.chat_service_clinic import ChatServiceClinic
        # from services.chat_service_doctor import ChatServiceDoctor
        # ChatServiceClinic.initialize_audio_assets()
        # ChatServiceDoctor.initialize_audio_assets()
        logger.info(f"--- Audio Assets Skip: Using S3 URLs Only ---")
        

        
    except Exception as e:
        logger.error(f"Startup Failure: {e}")
    
    yield
    
    await cache_handler.close_connection()
    logger.info(f"--- SHUTDOWN: {Config.APP_NAME} ---")

base_path = Config.API_BASE_PATH

app = FastAPI(
    lifespan=lifespan,
    docs_url=f"{base_path}/docs",
    openapi_url=f"{base_path}/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(chat_router, prefix=base_path)
app.include_router(booking_router, prefix=base_path)
app.include_router(audio_router, prefix=base_path)
app.include_router(upload_router, prefix=base_path)
app.include_router(tool_router, prefix=base_path)

@app.get("/health")
async def health_check():
    """Health check endpoint including cache status."""
    cache_status = "unknown"
    try:
        # Simple ping-like check
        if await cache_handler.set_value("health:ping", "pong", ttl=5):
            cache_status = "connected"
        else:
            cache_status = "error"
    except Exception as e:
        cache_status = f"disconnected: {str(e)}"

    return {
        "status": "ok" if cache_status == "connected" else "degraded", 
        "service": Config.APP_NAME,
        "cache": cache_status
    }


@app.get(f"{base_path}/health")
async def clinic_health_check():
    """Health check endpoint including cache status."""
    cache_status = "unknown"
    try:
        # Simple ping-like check
        if await cache_handler.set_value("health:ping", "pong", ttl=5):
            cache_status = "connected"
        else:
            cache_status = "error"
    except Exception as e:
        cache_status = f"disconnected: {str(e)}"

    return {
        "status": "ok" if cache_status == "connected" else "degraded", 
        "service": Config.APP_NAME,
        "cache": cache_status
    }