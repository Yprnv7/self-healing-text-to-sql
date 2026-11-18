FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
RUN pip install --no-cache-dir -e .

COPY src/ ./src/
COPY frontend/ ./frontend/

EXPOSE 8000

CMD ["uvicorn", "src.sql_agent.api:app", "--host", "0.0.0.0", "--port", "8000"]
