import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    APP_NAME = "SAM Bot"
    MODEL_NAME = "gemini-live-2.5-flash-native-audio"
    # Path to Backend/audio_assets derived from this file's location (Backend/infrastructure/config.py)

    
    API_BASE_URL = os.environ.get("API_BASE_URL")
    API_BASE_PATH = os.environ.get("API_BASE_PATH", "/clinic-bot/api")
    GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
    GOOGLE_CLOUD_PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT")
    GOOGLE_CLOUD_LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
    GOOGLE_APPLICATION_CREDENTIALS = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    AIMR_BOOKING_URL = os.environ.get('AIMR_BOOKING_URL')
    API_AUTH_TOKEN = os.environ.get("API_AUTHORIZATION_TOKEN")

    # Cache / Redis configuration
    # NOTE: The shared cache service for dev/uat populates CACHE_URL, CACHE_HOST, CACHE_PORT, CACHE_DB,
    # CACHE_TYPE, CACHE_PASSWORD (often empty) and ENABLE_CACHING.
    # We mirror the AIMR API behaviour by supporting both CACHE_URL and host/port/db.
    CACHE_URL = os.environ.get("CACHE_URL")
    REMOTE_CACHE_URL = os.environ.get("REMOTE_CACHE_URL")
    CACHE_HOST = os.environ.get("CACHE_HOST")
    CACHE_PORT = os.environ.get("CACHE_PORT")
    CACHE_PASSWORD = os.environ.get("CACHE_PASSWORD")
    CACHE_DB = os.environ.get("CACHE_DB")
    CACHE_TYPE = os.environ.get("CACHE_TYPE")
    ENABLE_CACHING = os.environ.get("ENABLE_CACHING", "true")

    CLINIC_DETAILS_URL = os.environ.get("CLINIC_DETAILS_URL")
    FILES_UPLOAD_URL = os.environ.get("FILES_UPLOAD_URL", f"{AIMR_BOOKING_URL}/files/upload")

    CLINIC_ID = None 
    CLINIC_NAME = None 
    DOCTOR_ID = None # Eg..."DOC_001"
    DOCTOR_NAME = None # Eg..."Doctor Name"

    
    # Booking Service Constants
    BOOKING_MAX_ATTEMPTS = 3
    # Booking Defaults
    DEFAULT_ADDRESS = " "

    DEFAULT_TERMS = "1"
    DEFAULT_CLINIC_PHONE_NUMBER = "123456789"
    
    @staticmethod
    def get_booking_source(language: str):
        """Returns the dynamic booking source based on user language."""
        from domain.models import Language
        norm_lang = Language.normalize(language)
        
        lang_map = {
            "english": ("en_IN", "English"),
            "hindi": ("hi_IN", "Hindi"),
            "kannada": ("kn_IN", "Kannada"),
            "tamil": ("ta_IN", "Tamil"),
            "telugu": ("te_IN", "Telugu"),
            "malayalam": ("ml_IN", "Malayalam"),
            "marathi": ("mr_IN", "Marathi"),
            "bengali": ("bn_IN", "Bengali"),
            "gujarati": ("gu_IN", "Gujarati"),
            "nepali": ("ne_NP", "Nepali"),
            "sinhala": ("si_LK", "Sinhala"),
            "arabic": ("ar_SA", "Arabic"),
            "swahili": ("sw_TZ", "Swahili"),
            "odia": ("or_IN", "Odia"),
            "assamese": ("as_IN", "Assamese"),
            "french": ("fr_FR", "French"),
            "spanish": ("es_ES", "Spanish"),
            "amharic": ("am_ET", "Amharic"),
            "konkani": ("kok_IN", "Konkani"),
            "urdu": ("ur_PK", "Urdu"),
            "dhivehi": ("dv_MV", "Dhivehi"),
            "nigerian pidgin": ("pcm_NG", "Nigerian Pidgin")
        }
        
        code, name = lang_map.get(norm_lang, ("en_IN", "English"))
        return [ { "type": "sam_ai", "language_code": code, "language_name": name } ]

    VISIT_FIRST_TIME_STATUS = "on"
    DEFAULT_REMINDER_STATUS = 0
    DEFAULT_CLINIC_TARGET_ID = None
    PATIENT_QUEUE_STATUS_SCHEDULED = "SCHEDULED"
    BOOKING_AFTERNOON = 13  # Booking afternoon cutoff 
    BOOKING_EVENING = 16 # Booking evening cutoff

    # Exchange Rates
    USD_TO_INR_RATE = 88
    
    INTENT_AUDIO_KEYS = {
        'booking': {
            'english': 'BT_en-IN',
            'hindi': 'BT_hi-IN',
            'kannada': 'BT_kn-IN',
            'tamil': 'BT_ta-IN',
            'telugu': 'BT_te-IN',
            'malayalam': 'BT_ml-IN',
            'odia': 'BT_or-IN',
            'marathi': 'BT_mr-IN',
            'bengali': 'BT_bn-IN',
            'assamese': 'BT_as-IN',
            'gujarati': 'BT_gu-IN',
            'nepali': 'BT_ne-NP',
            'sinhala': 'BT_si-LK',
            'swahili': 'BT_sw-TZ',
            'arabic': 'BT_ar-SA',
            'french': 'BT_fr-FR',
            'spanish': 'BT_es-ES',
            'amharic': 'BT_am-ET',
            'konkani': 'BT_kok-IN',
            'urdu': 'BT_ur-PK',
            'dhivehi': 'BT_dv-MV',
            'nigerian pidgin': 'BT_pcm-NG'
        },
        'confirmation': {
            'english': 'CP_en-IN',
            'hindi': 'CP_hi-IN',
            'kannada': 'CP_kn-IN',
            'tamil': 'CP_ta-IN',
            'telugu': 'CP_te-IN',
            'malayalam': 'CP_ml-IN',
            'odia': 'CP_or-IN',
            'marathi': 'CP_mr-IN',
            'bengali': 'CP_bn-IN',
            'assamese': 'CP_as-IN',
            'gujarati': 'CP_gu-IN',
            'nepali': 'CP_ne-NP',
            'sinhala': 'CP_si-LK',
            'swahili': 'CP_sw-TZ',
            'arabic': 'CP_ar-SA',
            'french': 'CP_fr-FR',
            'spanish': 'CP_es-ES',
            'amharic': 'CP_am-ET',
            'konkani': 'CP_kok-IN',
            'urdu': 'CP_ur-PK',
            'dhivehi': 'CP_dv-MV',
            'nigerian pidgin': 'CP_pcm-NG'
        },
        'identity_intro': {
            'english': 'CON_en-IN',
            'hindi': 'CON_hi-IN',
            'kannada': 'CON_kn-IN',
            'tamil': 'CON_ta-IN',
            'telugu': 'CON_te-IN',
            'malayalam': 'CON_ml-IN',
            'odia': 'CON_or-IN',
            'marathi': 'CON_mr-IN',
            'bengali': 'CON_bn-IN',
            'assamese': 'CON_as-IN',
            'gujarati': 'CON_gu-IN',
            'nepali': 'CON_ne-NP',
            'sinhala': 'CON_si-LK',
            'swahili': 'CON_sw-TZ',
            'arabic': 'CON_ar-SA',
            'french': 'CON_fr-FR',
            'spanish': 'CON_es-ES',
            'amharic': 'CON_am-ET',
            'konkani': 'CON_kok-IN',
            'urdu': 'CON_ur-PK',
            'dhivehi': 'CON_dv-MV',
            'nigerian pidgin': 'CON_pcm-NG'
        },
        'identity_new': {
            'english': 'PC_en-IN',
            'hindi': 'PC_hi-IN',
            'kannada': 'PC_kn-IN',
            'tamil': 'PC_ta-IN',
            'telugu': 'PC_te-IN',
            'malayalam': 'PC_ml-IN',
            'odia': 'PC_or-IN',
            'marathi': 'PC_mr-IN',
            'bengali': 'PC_bn-IN',
            'assamese': 'PC_as-IN',
            'gujarati': 'PC_gu-IN',
            'nepali': 'PC_ne-NP',
            'sinhala': 'PC_si-LK',
            'swahili': 'PC_sw-TZ',
            'arabic': 'PC_ar-SA',
            'french': 'PC_fr-FR',
            'spanish': 'PC_es-ES',
            'amharic': 'PC_am-ET',
            'konkani': 'PC_kok-IN',
            'urdu': 'PC_ur-PK',
            'dhivehi': 'PC_dv-MV',
            'nigerian pidgin': 'PC_pcm-NG'
        },
        'identity_otp': {
            'english': 'OTP_en-IN',
            'hindi': 'OTP_hi-IN',
            'kannada': 'OTP_kn-IN',
            'tamil': 'OTP_ta-IN',
            'telugu': 'OTP_te-IN',
            'malayalam': 'OTP_ml-IN',
            'odia': 'OTP_or-IN',
            'marathi': 'OTP_mr-IN',
            'bengali': 'OTP_bn-IN',
            'assamese': 'OTP_as-IN',
            'gujarati': 'OTP_gu-IN',
            'nepali': 'OTP_ne-NP',
            'sinhala': 'OTP_si-LK',
            'swahili': 'OTP_sw-TZ',
            'arabic': 'OTP_ar-SA',
            'french': 'OTP_fr-FR',
            'spanish': 'OTP_es-ES',
            'amharic': 'OTP_am-ET',
            'konkani': 'OTP_kok-IN',
            'urdu': 'OTP_ur-PK',
            'dhivehi': 'OTP_dv-MV',
            'nigerian pidgin': 'OTP_pcm-NG'
        },
        'identity_select': {
            'english': 'PS_en-IN',
            'hindi': 'PS_hi-IN',
            'kannada': 'PS_kn-IN',
            'tamil': 'PS_ta-IN',
            'telugu': 'PS_te-IN',
            'malayalam': 'PS_ml-IN',
            'odia': 'PS_or-IN',
            'marathi': 'PS_mr-IN',
            'bengali': 'PS_bn-IN',
            'assamese': 'PS_as-IN',
            'gujarati': 'PS_gu-IN',
            'nepali': 'PS_ne-NP',
            'sinhala': 'PS_si-LK',
            'swahili': 'PS_sw-TZ',
            'arabic': 'PS_ar-SA',
            'french': 'PS_fr-FR',
            'spanish': 'PS_es-ES',
            'amharic': 'PS_am-ET',
            'konkani': 'PS_kok-IN',
            'urdu': 'PS_ur-PK',
            'dhivehi': 'PS_dv-MV',
            'nigerian pidgin': 'PS_pcm-NG'
        }
    }

    @staticmethod
    def get_headers():
        return {'Authorization': Config.API_AUTH_TOKEN}
