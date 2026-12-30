# FIUBA Drillbotics 2027 — control loop, safety supervisor, operator HMI and practice plant.
# Everything runs locally and offline once the image is built (no Internet at test time).
#
#   docker compose up --build            practice plant + control loop + HMI (http://127.0.0.1:8080)
#
# See docker-compose.yml and the README ("Operator interface") for the official-server setup.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# Unprivileged user; run CSVs and reports go to /app/runs (mounted from the host).
RUN useradd --create-home --uid 1000 drill && mkdir -p runs && chown -R drill:drill runs
USER drill

EXPOSE 8080 4840
# Default: control loop with the HMI, waiting for the operator's RESET.
CMD ["python", "main.py", "--hmi", "--hmi-host", "0.0.0.0", "--seconds", "0"]
