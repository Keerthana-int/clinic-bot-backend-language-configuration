from services.tool_service_clinic import ToolServiceClinic

def test_dynamic_specialty_prioritization():
    doctors = [
        {
            "doctor_id": "DOC_PED",
            "doctor_name": "Dr. Kid Specialist",
            "doctor_speciality": "General Pediatrics",
            "experience": "10 years",
            "prioritization_rules": [
                {"specialty_keyword": "Pediatrics", "age_group": "0-18 years", "priority_score": 1}
            ]
        },
        {
            "doctor_id": "DOC_NEURO",
            "doctor_name": "Dr. Brain Expert",
            "doctor_speciality": "Neurosurgeon",
            "experience": "20 years",
            "prioritization_rules": [
                {"specialty_keyword": "Neurology", "age_group": "Above 18 years", "priority_score": 1}
            ]
        }
    ]

    print("\n--- Test 1: Standard Child (No Specialty Context) ---")
    results = ToolServiceClinic.prioritize_doctors(doctors, patient_age=5)
    for i, d in enumerate(results):
        print(f"{i+1}. {d['doctor_name']} ({d['doctor_speciality']})")
    
    # Assert Pediatrician is first
    assert results[0]['doctor_id'] == "DOC_PED"

    print("\n--- Test 2: Child with specialized need (Specialty Context: 'Neurosurgeon') ---")
    results = ToolServiceClinic.prioritize_doctors(doctors, patient_age=5, specialty_context="Neurosurgeon")
    for i, d in enumerate(results):
        print(f"{i+1}. {d['doctor_name']} ({d['doctor_speciality']})")

    # Assert Neurosurgeon is first because of specialty_context boost
    assert results[0]['doctor_id'] == "DOC_NEURO"
    print("\nSUCCESS: Dynamic re-ranking worked as expected!")

if __name__ == "__main__":
    test_dynamic_specialty_prioritization()
