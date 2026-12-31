FROM python:3.12-slim

WORKDIR /srv
COPY app/ app/

RUN useradd --system --uid 10001 api
USER api

EXPOSE 8080
CMD ["python", "-m", "app.server"]
