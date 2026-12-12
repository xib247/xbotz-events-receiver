FROM python:3.14-slim

WORKDIR /app
COPY receiver.py /app/receiver.py

# Spool lives under XDG_STATE_HOME; mount a volume there to persist events.
ENV XDG_STATE_HOME=/data/state \
    XBOTZ_EVENTS_PORT=8320
VOLUME ["/data/state"]
EXPOSE 8320

# XBOTZ_EVENTS_SECRET must be provided at runtime (compose env / -e), never baked in.
CMD ["python3", "/app/receiver.py"]
