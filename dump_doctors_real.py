import asyncio
import json
from infrastructure.database import cache_handler
from infrastructure.config import Config
from services.tool_service_clinic import ToolServiceClinic

async def dump_doctors():
    clinic_id = "CID_78"
    print(f"Syncing data for {clinic_id}...")
    await ToolServiceClinic.sync_clinic_data_to_cache(cache_handler, clinic_id)
    
    target_clinic = ToolServiceClinic._normalize_clinic_id(clinic_id)
    cache_key = f"clinic:{target_clinic}:doctors"
    
    doctors = await cache_handler.get_value(cache_key)
    if not doctors:
        print("No doctors found in cache.")
    else:
        print(json.dumps(doctors, indent=2))

if __name__ == "__main__":
    asyncio.run(dump_doctors())
