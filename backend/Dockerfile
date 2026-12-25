FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home app
COPY hirebee_api ./hirebee_api
USER app
EXPOSE 8000
CMD ["sh", "-c", "python -m hirebee_api.cli migrate && exec uvicorn hirebee_api.main:app --host 0.0.0.0 --port 8000 --no-access-log"]
