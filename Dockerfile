FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 nexus \
    && useradd --uid 10001 --gid nexus --create-home nexus \
    && mkdir /app/data && chown nexus:nexus /app/data
COPY --chown=nexus:nexus nexus/ nexus/
COPY --chown=nexus:nexus demo_service/ demo_service/
USER nexus
CMD ["python", "-m", "uvicorn", "nexus.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
