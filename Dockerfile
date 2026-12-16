FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY identity/ ./identity/
COPY templates/ ./templates/
COPY dist/ ./dist/
USER 10002:20001
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "--umask", "007", "--no-control-socket", "--worker-tmp-dir", "/tmp", "identity.app:create_app()"]
