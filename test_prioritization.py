import sys
import os

# Mock dependencies or adjust sys.path
sys.path.append(".")

# Importing the actual class to test
from services.tool_service_clinic import ToolServiceClinic

# Mock doctors
mock_doctors = [
    {
        "doctor_name": "Dr. Pedi (Pediatrician)",
        "speciality_category": "Pediatrics",
        "experience": "10 years",
        "prioritization_rules": [{"age_group": "0-18 years", "specialty_keyword": "Pediatrics", "priority_score": 1}]
    },
    {
        "doctor_name": "Dr. Neuro (Neurologist)",
        "speciality_category": "Neurology",
        "experience": "15 years",
        "prioritization_rules": []
    },
    {
        "doctor_name": "Dr. Gen (General Physician)",
        "speciality_category": "General Physician",
        "experience": "5 years",
        "prioritization_rules": []
    }
]

def test_case(name, age, context):
    print(f"\n--- TEST: {name} (Age: {age}, Context: '{context}') ---")
    results = ToolServiceClinic.prioritize_doctors(mock_doctors, age, specialty_context=context)
    for i, doc in enumerate(results):
        print(f"{i+1}. {doc['doctor_name']} | P Score: {doc.get('priority_score')} | Exp: {doc.get('experience_years')}")

# Run Tests
# 1. Child with minor issue -> Pediatrician should be 1st (P0)
test_case("Child + Minor (Cold)", 10, "cold")

# 2. Child with serious issue -> Neurologist should be 1st (P0)
test_case("Child + Serious (Brain Tumor)", 10, "brain tumor")

# 3. Adult with eye issue -> Visionary mapping check (should map to nothing if no ophthalmologist)
test_case("Adult + Vision", 30, "vision")

# 4. Fuzzy check for "code" (should map to cold/minor if child)
test_case("Child + Code (Typo)", 10, "code")
