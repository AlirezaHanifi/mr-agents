# Standard library only: the build copies files and downloads nothing.
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

WORKDIR /app
COPY src ./src
COPY scenarios ./scenarios
COPY local ./local
RUN chmod -R a+rX /app

ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["python", "-m", "doc_drift_agent", "run"]
