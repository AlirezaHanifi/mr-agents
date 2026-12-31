# The image of the CI jobs. git reads the merge request; the agents need only Python itself.
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

RUN apt-get update \
  && apt-get install --yes --no-install-recommends git \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY src ./src
COPY scenarios ./scenarios
COPY local ./local
COPY ci ./ci
RUN printf '#!/bin/sh\nexec python -m mr_agents "$@"\n' >/usr/local/bin/mr-agents \
  && chmod 755 /usr/local/bin/mr-agents && chmod -R a+rX /app

# Safe path: a job starts in the checkout, and a json.py in there must not be imported.
ENV PYTHONPATH=/app/src PYTHONSAFEPATH=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["mr-agents"]
