
from datetime import datetime, date
from domain.models import PricingRates

def calculate_turn_cost(prompt_details, response_details):
    """Calculates the cost of a turn based on token counts and modality."""
    cost = 0.0
    for d in prompt_details:
        count = d.get("tokenCount") or 0
        modality = d.get("modality", "TEXT").upper()
        if modality == "AUDIO":
            cost += (count / 1_000_000) * PricingRates.INPUT_AUDIO
        else:
            cost += (count / 1_000_000) * PricingRates.INPUT_TEXT

    for d in response_details:
        count = d.get("tokenCount") or 0
        modality = d.get("modality", "TEXT").upper()
        if modality == "AUDIO":
            cost += (count / 1_000_000) * PricingRates.OUTPUT_AUDIO
        else:
            cost += (count / 1_000_000) * PricingRates.OUTPUT_TEXT
            
    return round(cost, 6)

def calculate_age(dob_str: str) -> str:
    if not dob_str: return "Unknown"
    try:
        dob = datetime.strptime(dob_str, "%Y-%m-%d").date()
        today = date.today()
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        return str(age)
    except ValueError:
        return "Unknown"

def parse_date_flexible(date_str: str) -> str:
    """
    Parses various date formats and returns YYYY-MM-DD.
    """
    if not date_str: return ""
    
    # 1. Clean input
    clean_date = date_str.strip().replace(",", " ").replace(".", "-").replace("/", "-")
    
    # 2. Try formats
    formats = [
        "%Y-%m-%d", "%d-%m-%Y",
        "%d %b %Y", "%d %B %Y",
        "%b %d %Y", "%B %d %Y",
        "%Y %m %d"
    ]
    
    for fmt in formats:
        try:
             # handle cases like "20th Feb" by removing 'st', 'nd', 'rd', 'th'? 
             # For now, rely on standard formats. LLMs usually give clean dates if prompted, 
             # but "Feb 20, 2026" becomes "Feb 20 2026" above.
             dt = datetime.strptime(clean_date, fmt)
             return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
            
    # Return original if fail, to let strict validation fail it if needed, or handle downstream
    return date_str

def parse_time_flexible(time_str: str) -> str:
    """
    Parses various time formats (12h/24h) and returns HH:MM (24h).
    """
    if not time_str: return ""
    
    clean_time = time_str.lower().replace(".", "").replace(" ", "").strip()
    
    # Standardize am/pm spacing for strptime if needed, but easier to use clean list
    try:
        # 1. Check for simple integers like "2" -> "14:00" ?? No, "2pm"
        # If user says "2", implies 14:00 usually in clinic context? Or 02:00?
        # Let's try standard parsing first.
        
        # Formats to try on ORIGINAL string (with gentle cleanup)
        t_formats = [
            "%H:%M", "%I:%M%p", "%I%p", "%H%M"
        ]
        
        # Prepare variants
        # "2pm" -> "02pm" -> strptime("%I%p")
        # "2:00pm" -> "02:00pm"
        
        compare_str = clean_time
        
        # Handle "2pm" -> match %I%p
        # Handle "14:00" -> match %H:%M
        
        for fmt in t_formats:
            try:
                t = datetime.strptime(compare_str, fmt)
                return t.strftime("%H:%M")
            except ValueError:
                pass
                
        # Handle "at 2" case? usually handled by LLM extraction.
        
        return time_str
        
    except Exception:
        return time_str
