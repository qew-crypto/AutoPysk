FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY watchdog.py worker.py ./
USER 65532:65532
CMD ["python", "worker.py"]
