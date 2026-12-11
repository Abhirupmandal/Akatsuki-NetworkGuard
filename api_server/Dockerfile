FROM python:3.12-slim

RUN useradd --create-home --shell /bin/bash appuser && mkdir -p /data && chown -R appuser:appuser /data

WORKDIR /app

COPY api_server/requirements.txt /app/api_server/requirements.txt
RUN pip install --no-cache-dir -r /app/api_server/requirements.txt

COPY --chown=appuser:appuser api_server /app/api_server
COPY --chown=appuser:appuser frontend/src/data/mock-data.json /app/frontend/src/data/mock-data.json

USER appuser
WORKDIR /app/api_server
EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
