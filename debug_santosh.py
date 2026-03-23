import sys
import os
sys.path.append(".")
from services.tool_service_clinic import ToolServiceClinic

# Real Dr. Santosh data from dump
mock_doctors = [
    {
        "doctor_name": "Dr Balachandra BV (Pediatrician)",
        "speciality_category": "Consultant Pediatrician & Allergy Asthma Specialist",
        "experience": " 17 years+ Experience",
        "prioritization_rules": [
            {"specialty_keyword": "Pediatrics", "age_group": "0-18 years", "priority_score": 1}
        ]
    },
    {
        "doctor_name": "Dr Santosh Kumar PK (Physician)",
        "speciality_category": "Consultant - Physician & Cardio-Diabetologist",
        "experience": "24 years of Experiences",
        "prioritization_rules": [
            {"specialty_keyword": "General Physician", "age_group": "Above 18 years", "priority_score": 1}
        ]
    }
]

def test_case(name, age, context):
    print(f"\n--- TEST: {name} (Age: {age}, Context: '{context}') ---")
    results = ToolServiceClinic.prioritize_doctors(mock_doctors, age, specialty_context=context)
    for i, doc in enumerate(results):
        print(f"{i+1}. {doc['doctor_name']} | P Score: {doc.get('priority_score')} | Exp: {doc.get('experience_years')}")

test_case("10y Child + Cold", 10, "cold")
