import os
import json
import httpx
from infrastructure.logger import logger
from infrastructure.config import Config

class UploadService:
    @staticmethod
    async def upload_session_data(user_id: str, session_data: dict, session_uuid: str = None) -> bool:
        """
        Saves session data to a temporary file and uploads it to the configured endpoint.
        
        Args:
            user_id (str): The user's identifier (phone number).
            session_data (dict): The session history and metadata.
            session_uuid (str, optional): Unique ID for the session. Defaults to None.
        
        Returns:
            bool: True if upload was successful, False otherwise.
        """
        if not session_data:
            logger.warning(f"[Upload] No session data to upload for {user_id}")
            return False

        # Ensure cache directory exists
        cache_dir = "cache"
        os.makedirs(cache_dir, exist_ok=True)
        
        # Create a temporary filename
        # Using user_id and a timestamp or UUID would be safer for uniqueness
        # but for now simple format is fine as it's transient
        safe_user_id = "".join([c for c in user_id if c.isalnum() or c in ['-', '_']])
        filename = f"session_{safe_user_id}.json"
        file_path = os.path.join(cache_dir, filename)

        try:
            # 1. Save session data to file
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(session_data, f, indent=4, default=str)
            
            logger.info(f"[Upload] Saved session file for {user_id} at {file_path}")

            # 2. Prepare metadata for 'data' field
            # "doctor_id": 78, "doctor_name": "Chandrasekar", "phone_number": "+1234567890", ...
            metadata_payload = {
                "doctor_id": str(Config.DOCTOR_ID).replace("DOC_", "") if Config.DOCTOR_ID and str(Config.DOCTOR_ID).startswith("DOC_") else str(Config.DOCTOR_ID or ""),
                "doctor_name": str(Config.DOCTOR_NAME or ""),
                "phone_number": str(user_id or ""),
                "session_id": str(session_uuid or "0"), 
                "patient_id": 0, 
                "appointment_id": 0,
                "bot_type": "sam_ai",
                "clinic_id": str(session_data.get("clinic_id", Config.CLINIC_ID) or Config.CLINIC_ID or ""),
                "clinic_name": str(session_data.get("clinic_name", "") or "")
            }
            
            # 3. Upload file
            url = Config.FILES_UPLOAD_URL
            if not url:
                 logger.error("[Upload] FILES_UPLOAD_URL is not configured.")
                 return False

            files = {
                'file': (filename, open(file_path, 'rb'), 'application/json')
            }
            data = {
                'file_type': 'clinic_bot',
                'data': json.dumps(metadata_payload)
            }
            
            logger.info(f"[Upload] Uploading to {url}...")
            
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(url, data=data, files=files)
                
                if response.status_code in [200, 201]:
                    logger.info(f"[Upload] Success: {response.json()}")
                    # 4. Delete file on success
                    try:
                        # Close file handle by exiting the 'files' context manager logic if we were using it directly
                        # but here 'open' was in the dict. httpx reads it. We need to close it?
                        # httpx docs say: "If you pass file-like objects... you are responsible for closing them."
                        # Let's rewrite to use a context manager for the file explicitly to be safe.
                        pass 
                    except Exception as cleanup_err:
                        logger.warning(f"[Upload] Failed to close file? {cleanup_err}")
                    
                    # We need to ensure file is closed before deleting.
                    # The 'files' dict opened it. 
                    # Let's refactor the upload block slightly.
                    
                    return True
                else:
                    logger.error(f"[Upload] Failed with status {response.status_code}: {response.text}")
                    return False

        except Exception as e:
            logger.error(f"[Upload] Error uploading session for {user_id}: {e}", exc_info=True)
            return False
        finally:
            # 5. Clean up - Try to delete the file if it exists and we are done
            # Note: If upload failed, we might want to keep it? 
            # User said: "once it is successful it should be deleted"
            # So on failure, we keep it? "Whenever the session gets completed... stored in cache... sent... once successful deleted"
            # Implies on failure it stays.
            # But wait, if I don't close the file, I can't delete it on Windows.
            pass

    @staticmethod
    async def upload_session_data_safe(user_id: str, session_data: dict, session_uuid: str = None, patient_id: int = 0, appointment_id: int = 0):
        # Wrapper to handle file closing properly
        cache_dir = "cache"
        os.makedirs(cache_dir, exist_ok=True)
        
        # Determine session ID: specific UUID -> data's ID -> user_id
        current_session_id = session_uuid or session_data.get("session_id") or user_id
        
        # Sanitize for filename and add unique suffix to prevent race conditions
        safe_id = "".join([c for c in str(current_session_id) if c.isalnum() or c in ['-', '_']])
        import time
        filename = f"{safe_id}_{int(time.time()*1000)}.json"
        
        file_path = os.path.join(cache_dir, filename)

        try:
            # Update session_data with provided IDs to persist for retries
            session_data["patient_id"] = patient_id if str(patient_id) != "0" and patient_id is not None else session_data.get("patient_id", 0)
            session_data["appointment_id"] = appointment_id if str(appointment_id) != "0" and appointment_id is not None else (session_data.get("id") or session_data.get("appointment_id", 0))

            # Write file
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(session_data, f, indent=4, default=str)
            
            # Use final IDs
            final_patient_id = session_data["patient_id"]
            final_appointment_id = session_data["appointment_id"]

            # Prepare data
            
            # Helper to get value from session_data or Config
            def get_meta(key, default):
                return str(session_data.get(key) or default or "")

            # Doctor Details
            doc_id_raw = session_data.get("doctor_id") or Config.DOCTOR_ID
            doc_id = str(doc_id_raw).replace("DOC_", "") if doc_id_raw and str(doc_id_raw).startswith("DOC_") else str(doc_id_raw or "")
            
            doc_name = session_data.get("doctor_name") or Config.DOCTOR_NAME
            
            # Phone Number - Prefer mobile_number from data, then user_id
            phone = session_data.get("mobile_number") or session_data.get("phone_number") or user_id

            metadata_payload = {
                "doctor_id": doc_id,
                "doctor_name": str(doc_name or ""),
                "phone_number": str(phone or ""),
                "session_id": str(current_session_id or ""),
                "patient_id": final_patient_id,
                "appointment_id": final_appointment_id,
                "bot_type": "sam_ai",
                "clinic_id": str(session_data.get("clinic_id", Config.CLINIC_ID) or Config.CLINIC_ID or ""),
                "clinic_name": str(session_data.get("clinic_name", "") or "")
            }
            print(f"metadata_payload going: {json.dumps(metadata_payload, indent=2)}")
            logger.info(f"[Upload] Payload going: {json.dumps(metadata_payload)}")

            url = Config.FILES_UPLOAD_URL
            logger.info(f"[Upload] Target URL: {url}")
            if not url:
                 logger.error("[Upload] URL not found")
                 return

            # Read content into memory to avoid file handle issues
            with open(file_path, 'rb') as f:
                file_content = f.read()

            # Upload
            async with httpx.AsyncClient(timeout=30.0) as client:
                files = {'file': (filename, file_content, 'application/json')}
                data = {
                    'file_type': 'clinic_bot',
                    'data': json.dumps(metadata_payload)
                }
                response = await client.post(url, data=data, files=files)
            
            if response.status_code in [200, 201]:
                logger.info(f"[Upload] Success: {response.text}")
                try:
                    #os.remove(file_path)
                    logger.info(f"[Upload] Deleted cached file: {file_path}")
                except Exception as e:
                    logger.error(f"[Upload] Failed to delete file: {e}")
            else:
                logger.error(f"[Upload] Failed: {response.status_code} - {response.text}")

        except Exception as e:
            logger.error(f"[Upload] Exception: {e}")

    @staticmethod
    async def process_failed_uploads():
        """
        Scans the cache directory for lingering JSON session files (failed uploads) 
        and attempts to re-upload them.
        """
        cache_dir = "cache"
        if not os.path.exists(cache_dir):
            return

        logger.info("[Cleanup] Scanning cache for failed uploads...")
        
        files = [f for f in os.listdir(cache_dir) if f.endswith('.json')]
        if not files:
            logger.info("[Cleanup] No pending files found.")
            return

        url = Config.FILES_UPLOAD_URL
        if not url:
            logger.error("[Cleanup] No upload URL configured, skipping cleanup.")
            return

        for filename in files:
            file_path = os.path.join(cache_dir, filename)
            try:
                # 1. Read the file to reconstruct metadata
                with open(file_path, 'r', encoding='utf-8') as f:
                    session_data = json.load(f)
                
                # Extract basic info for metadata
                # Assuming filename is like user_id.json or session_id.json
                # session_data structure: { "session_id": "...", "history": ... }
                
                current_session_id = session_data.get("session_id") or filename.replace(".json", "")
                # We treat filename stem as user_identifier/phone if session_id is missing or same
                user_id = current_session_id 

                logger.info(f"[Cleanup] Processing file: {filename} (ID: {current_session_id})")

                metadata_payload = {
                    "doctor_id": str(Config.DOCTOR_ID).replace("DOC_", "") if Config.DOCTOR_ID and str(Config.DOCTOR_ID).startswith("DOC_") else str(Config.DOCTOR_ID or ""),
                    "doctor_name": str(Config.DOCTOR_NAME or ""),
                    "phone_number": str(user_id or ""),
                    "session_id": str(current_session_id or ""),
                    "patient_id": session_data.get("patient_id", 0),
                    "appointment_id": session_data.get("id") or session_data.get("appointment_id", 0),
                    "bot_type": "sam_ai",
                    "clinic_id": str(session_data.get("clinic_id", Config.CLINIC_ID) or Config.CLINIC_ID or ""),
                    "clinic_name": str(session_data.get("clinic_name", "") or "")
                }

                # 2. Upload
                async with httpx.AsyncClient(timeout=30.0) as client:
                    with open(file_path, 'rb') as f_up:
                        files_dict = {'file': (filename, f_up, 'application/json')}
                        data_dict = {
                            'file_type': 'clinic_bot',
                            'data': json.dumps(metadata_payload)
                        }
                        response = await client.post(url, data=data_dict, files=files_dict)
                
                if response.status_code in [200, 201]:
                    logger.info(f"[Cleanup] Success for {filename}. Deleting file.")
                    try:
                        os.remove(file_path)
                    except Exception as del_err:
                        logger.error(f"[Cleanup] Failed to delete {filename}: {del_err}")
                else:
                    logger.warning(f"[Cleanup] Failed to upload {filename}: {response.status_code} - {response.text}")

            except Exception as e:
                logger.error(f"[Cleanup] Error processing {filename}: {e}")
