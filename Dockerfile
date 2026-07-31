# dayilixiang-v4: LEO constellation real-time interactive simulation platform
# Reproducible environment for validation experiments and benchmarks.
#
# Build:  docker build -t dayilixiang-v4 .
# Run:    docker run --rm dayilixiang-v4 python tools/reproduce_all.py --quick
# Full:   docker run --rm dayilixiang-v4 python tools/reproduce_all.py

FROM python:3.12-slim

WORKDIR /app

# System deps (matplotlib needs libfreetype).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libfreetype6 libpng16-16 && \
    rm -rf /var/lib/apt/lists/*

# Python deps.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

# Project source.
COPY . .

# Default: run full reproduction suite.
CMD ["python", "tools/reproduce_all.py"]
