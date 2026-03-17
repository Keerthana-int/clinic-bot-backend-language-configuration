# Clinic Bot Backend
# Backend Setup Guide

## 1. Clone the Repository
```bash
git clone https://github.com/Aadya-health-sciences-pvt-ltd/clinic_bot_backend.git
cd clinic_bot_backend
```

## 2. Set Environment Variables
Create a `.env` file in the project root and add:
```
GOOGLE_API_KEY=xxxxx
DOCTOR_API_URL=xxxxxx
```

## 3. Create a Virtual Environment (Standard Python)
```bash
python3 -m venv clinic-env
```

### Activate it:
#### macOS/Linux:
```bash
source clinic-env/bin/activate
```
#### Windows:
```bash
clinic-env\Scripts\activate
```

## 4. Create a Conda Environment (Alternative Option)
```bash
conda create -n clinic-env python=3.10
conda activate clinic-env
```

## 5. Install Dependencies
```bash
pip install -r requirements.txt
```

## 6. Run the Server
```bash
uvicorn main:app
```
App runs at: **http://localhost:8000**
