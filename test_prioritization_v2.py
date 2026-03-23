import sys
import os

# Mock dependencies or adjust sys.path
sys.path.append(".")

# Importing the actual class to test
from services.tool_service_clinic import ToolServiceClinic

# Mock doctors based on real data
mock_doctors = [
    {
        "doctor_name": "Dr Balachandra BV (Pediatrician)",
        "speciality_category": "Consultant Pediatrician & Allergy Asthma Specialist",
        "experience": " 17 years+ Experience",
        "prioritization_rules": [
            {"specialty_keyword": "Pediatrics", "age_group": "0-18 years", "priority_score": 1},
            {"specialty_keyword": "Allergy", "age_group": "All", "priority_score": 1}
        ]
    },
    {
        "doctor_name": "Dr. Usha Shree (Ophthalmologist)",
        "speciality_category": "Visionary Expert in Retinal Health: Transforming Lives One Eye at a Time.",
        "experience": "12 years of Experiences",
        "prioritization_rules": [{"specialty_keyword": "Ophthalmology", "age_group": "All", "priority_score": 1}]
    }
]

def test_case(name, age, context):
    print(f"\n--- TEST: {name} (Age: {age}, Context: '{context}') ---")
    results = ToolServiceClinic.prioritize_doctors(mock_doctors, age, specialty_context=context)
    for i, doc in enumerate(results):
        print(f"{i+1}. {doc['doctor_name']} | P Score: {doc.get('priority_score')} | Exp: {doc.get('experience_years')}")

# Run Tests
# 1. Child with eye issue -> Should show Pediatrician (Dr Balachandra) P0 if minor
test_case("Child + Eye (Minor)", 10, "eye")

# 2. Adult with eye issue -> Should show Ophthalmologist (Dr Usha) P0
test_case("Adult + Visionary", 30, "eye visionary")

# 3. Adult with allergy issue -> Should show Dr Balachandra (P0)
test_case("Adult + Allergy", 30, "allergy")
