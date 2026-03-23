import os
import io
import json
import zipfile
import xml.etree.ElementTree as ET
import pandas as pd
from google import genai
from google.genai import types
from infrastructure.config import Config
from infrastructure.logger import logger
from infrastructure.vertex_client import get_vertex_client

report_vertex_client = get_vertex_client()

class ReportService:
    @staticmethod
    def _extract_text_from_docx(file_bytes: bytes) -> str:
        """Extracts text from a .docx file using standard libraries."""
        try:
            with io.BytesIO(file_bytes) as f:
                with zipfile.ZipFile(f) as z:
                    xml_content = z.read('word/document.xml')
            
            tree = ET.fromstring(xml_content)
            # Find all text nodes in the XML namespace for Word
            namespaces = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            text_nodes = tree.findall('.//w:t', namespaces)
            return '\n'.join([node.text for node in text_nodes if node.text])
        except Exception as e:
            logger.error(f"Docx Extraction Error: {e}")
            return "Error extracting text from DOCX."

    @staticmethod
    def _extract_text_from_excel(file_bytes: bytes) -> str:
        """Extracts text from Excel/CSV using pandas."""
        try:
            # Try reading as Excel first
            try:
                df = pd.read_excel(io.BytesIO(file_bytes))
            except:
                # Fallback to CSV
                df = pd.read_csv(io.BytesIO(file_bytes))
            
            return df.to_markdown(index=False)
        except Exception as e:
            logger.error(f"Excel Extraction Error: {e}")
            return "Error extracting text from Excel."

    @staticmethod
    async def process_report_file(file_bytes: bytes, mime_type: str = "application/pdf"):
        """
        Processes a medical report file using Gemini Flash 2.5 to extract abnormal findings.
        Supports: PDF, Image (JPEG/PNG), Docx, Excel/CSV.
        """
        try:
            # Use Global Vertex AI Client
            client = report_vertex_client
            
            contents = []
            
            # --- FILE TYPE HANDLERS ---
            
            # 1. IMAGES & PDF (Native Support)
            if mime_type in ["application/pdf", "image/jpeg", "image/png", "image/jpg"]:
                if mime_type == "image/jpg": mime_type = "image/jpeg" # Normalize
                contents.append(
                    types.Part.from_bytes(
                        data=file_bytes,
                        mime_type=mime_type
                    )
                )
            
            # 2. DOC/DOCX (Text Extraction)
            elif "word" in mime_type or mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
                extracted_text = ReportService._extract_text_from_docx(file_bytes)
                contents.append(f"Context from Uploaded Document:\n{extracted_text}")
            
            # 3. EXCEL/CSV (Text Extraction)
            elif "excel" in mime_type or "spreadsheet" in mime_type or "csv" in mime_type:
                extracted_text = ReportService._extract_text_from_excel(file_bytes)
                contents.append(f"Context from Uploaded Spreadsheet:\n{extracted_text}")
            
            # 4. Fallback (Try Native or Text)
            else:
                logger.warning(f"Unknown mime_type {mime_type}, attempting native upload.")
                contents.append(
                    types.Part.from_bytes(
                        data=file_bytes,
                        mime_type=mime_type
                    )
                )

            prompt = """
            Scan the attached medical report(s) and extract ONLY the ABNORMAL parameters and significant findings.
            
            Return the results as a flat JSON list of objects.
            
            **CRITICAL:** 
            - If the input is a spreadsheet/table, analyze the values against standard reference ranges (if provided in the text/columns) or general medical knowledge to determine 'High/Low/Abnormal'.
            - Map "section" names to standard clinical categories (CBC, URINE ANALYSIS, etc.).
            
            For each abnormal parameter, create an object with these exact keys:
            - section: The concise category
            - parameter: The test name
            - value: The result value with units
            - status: High, Low, Positive, Abnormal, etc.
            
            Expected JSON format:
            [
              {
                "section": "CBC",
                "parameter": "MCV",
                "value": "81.4 fL",
                "status": "Low"
              }
            ]
            
            If no abnormal findings are found, return an empty list: []
            """
            
            contents.append(prompt)
            
            logger.info(f"ReportService: Sending report ({mime_type}) to Gemini for analysis...")

            model_id = Config.REPORT_MODEL_NAME
            
            import tenacity
            from tenacity import AsyncRetrying, wait_random_exponential, stop_after_attempt, retry_if_exception

            async for attempt in AsyncRetrying(
                wait=wait_random_exponential(min=1, max=10),
                stop=stop_after_attempt(3),
                retry=retry_if_exception(lambda e: "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)),
                reraise=True
            ):
                with attempt:
                    response = await client.aio.models.generate_content(
                        model=model_id,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            response_mime_type='application/json'
                        )
                    )
            
            text = response.text
             # Clean markdown json blocks if present
            if "```json" in text:
                text = text.replace("```json", "").replace("```", "")
            elif "```" in text:
                text = text.replace("```", "")
            
            logger.info("ReportService: Analysis complete.")
            return text.strip()

        except Exception as e:
            logger.error(f"ReportService Error: {e}")
            raise e
