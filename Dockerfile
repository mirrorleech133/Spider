# Python base image
FROM python:3.10-slim

# FFmpeg aur Node.js install karna (Kyunki Railway pe by default nahi hote)
RUN apt-get update && apt-get install -y \
    ffmpeg \
    nodejs \
    npm \
    git \
    && rm -rf /var/lib/apt/lists/*

# Working directory set karo
WORKDIR /app

# Requirements copy aur install karo
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Baaki saara code copy karo
COPY . .

# Bot ko start karne ka command (Agar tumhari file ka naam uploader.py hai)
CMD ["python", "uploader.py"]