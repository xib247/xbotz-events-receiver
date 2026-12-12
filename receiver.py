#!/usr/bin/env python3
"""xbotz events-webhook receiver.

Receives Telegram-event POSTs from xbotz's events-webhook forwarder and
spools them durably (one JSON object per line) for an agent or script to
read. Python standard library only — no dependencies.

Protocol:
- POST /events, Content-Type: application/json.
- Headers: X-Xbotz-Event: <event_type> (default "message"),
  X-Xbotz-Signature: sha256=<hex> (HMAC-SHA256 of the raw body bytes,
  key = events_webhook_secret). User-Agent: xbotz-events-webhook/1.0.
- Body: compact JSON envelope + full Pyrogram Message:
  {event_id "<bot_id>:<message_id>", bot_id, bot_username, event_type,
   chat_id, chat_title, message_id, sender_id, sender_name, text,
   timestamp, message: {...}}.
- The forwarder has a 5 s POST timeout and counts non-2xx as a failure
  (5 consecutive failures disables the webhook), so this receiver answers
  fast and only 2xx a verified, spooled event.

Behaviour:
- Verifies the HMAC with XBOTZ_EVENTS_SECRET (from the environment).
  Missing/invalid signature -> 401. No secret configured -> 503
  (fail closed).
- Dedups by event_id (in-memory set, seeded from the spool on startup).
- Appends the full envelope to the spool and refreshes latest.json.
  Returns 200 {"ok": true, "event_id": ...}.
- GET /health -> 200 {"status": "ok", "events": N,
  "secret_configured": bool}. GET / -> short description. Else 404.

Configuration (environment):
- XBOTZ_EVENTS_SECRET  required; must match events_webhook_secret in /webhook.
- XBOTZ_EVENTS_PORT    listen port (default 8320).
- XDG_STATE_HOME       spool parent (default ~/.local/state);
                       spool is $XDG_STATE_HOME/xbotz-events/events.jsonl.

Run:
    XBOTZ_EVENTS_SECRET='<secret from /webhook>' python3 receiver.py
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("XBOTZ_EVENTS_PORT", "8320"))
MAX_BODY_BYTES = 5 * 1024 * 1024  # 5 MiB — a full Message object is far smaller.

STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "xbotz-events"
SPOOL = STATE_DIR / "events.jsonl"
LATEST = STATE_DIR / "latest.json"

SECRET = os.environ.get("XBOTZ_EVENTS_SECRET", "")


def _load_seen() -> set[str]:
    seen: set[str] = set()
    try:
        with SPOOL.open() as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    seen.add(json.loads(line).get("event_id", ""))
                except Exception:
                    continue
    except FileNotFoundError:
        pass
    return {s for s in seen if s}


SEEN: set[str] = set()
EVENT_COUNT = 0


def _spool_append(envelope: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    line = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    with SPOOL.open("a") as f:
        f.write(line + "\n")
        f.flush()
    tmp = LATEST.with_suffix(".tmp")
    tmp.write_text(line)
    tmp.replace(LATEST)


def _verify_signature(body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={expected}", header)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # keep stdout clean; we log our own lines
        pass

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        if self.path == "/health":
            self._send_json(200, {"status": "ok", "events": EVENT_COUNT, "secret_configured": bool(SECRET)})
        elif self.path == "/":
            self._send_json(
                200,
                {"service": "xbotz-events-receiver", "post": "/events", "health": "/health"},
            )
        else:
            self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - http.server naming
        global EVENT_COUNT
        if self.path != "/events":
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        if not SECRET:
            self._send_json(503, {"ok": False, "error": "receiver not configured (no secret)"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(413, {"ok": False, "error": "bad content length"})
            return
        body = self.rfile.read(length)
        if not _verify_signature(body, self.headers.get("X-Xbotz-Signature")):
            self._send_json(401, {"ok": False, "error": "bad signature"})
            return
        try:
            envelope = json.loads(body)
        except Exception:
            self._send_json(400, {"ok": False, "error": "bad json"})
            return
        if not isinstance(envelope, dict):
            self._send_json(400, {"ok": False, "error": "envelope must be an object"})
            return
        event_id = str(envelope.get("event_id") or f"no-id:{hashlib.sha256(body).hexdigest()[:12]}")
        if event_id in SEEN:
            self._send_json(200, {"ok": True, "event_id": event_id, "duplicate": True})
            return
        SEEN.add(event_id)
        _spool_append(envelope)
        EVENT_COUNT += 1
        text = str(envelope.get("text") or "")[:120].replace("\n", " ")
        print(
            f"event {event_id} bot={envelope.get('bot_id')} chat={envelope.get('chat_id')} "
            f"from={envelope.get('sender_id')} text={text!r}",
            flush=True,
        )
        # TODO: act on the event here (wake your agent, forward, ...).
        self._send_json(200, {"ok": True, "event_id": event_id})


def main() -> None:
    global EVENT_COUNT
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    seen = _load_seen()
    SEEN.update(seen)
    EVENT_COUNT = len(seen)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"xbotz-events-receiver listening on 0.0.0.0:{PORT} (spool={SPOOL}, seen={len(seen)})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
