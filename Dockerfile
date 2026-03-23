# Use a minimal Python base image
FROM python:3.11-slim

# Set working directory in container
WORKDIR /app

# Copy requirements first (to leverage Docker layer caching)
COPY requirements.txt .

# Install dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy all project files
COPY . .

# Expose port (must match ECS target group / container_port 5000)
EXPOSE 5000
# Default command
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "5000"]