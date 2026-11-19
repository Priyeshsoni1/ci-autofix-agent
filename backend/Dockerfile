FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Docker CLI only (no daemon). The worker talks to the isolated
# Docker-in-Docker sandbox daemon over TCP; the host socket is never mounted.
COPY --from=docker:27-cli /usr/local/bin/docker /usr/local/bin/docker

WORKDIR /srv/backend
COPY requirements.txt /srv/requirements.txt
COPY backend/requirements-dev.txt /srv/backend/requirements-dev.txt
RUN pip install -r /srv/backend/requirements-dev.txt

COPY backend/ /srv/backend/

RUN useradd --create-home --uid 10001 app && chown -R app /srv
USER app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
