from google import genai
from google.genai import types

class FormToolService:
    @staticmethod
    def get_tool_definition():
        """
        Returns the tool definition for form filling.
        """
        return types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name="update_patient_form",
                    description="Updates the patient form with extracted details.",
                    parameters=types.Schema(
                        type="OBJECT",
                        properties={
                            "name": types.Schema(type="STRING", description="Patient's Full Name"),
                            "dob": types.Schema(type="STRING", description="Date of Birth in YYYY-MM-DD or readable format"),
                            "gender": types.Schema(type="STRING", description="Gender (Male, Female, Other)"),
                        },
                        required=["name"]
                    )
                )
            ]
        )
