# xbotz-events-receiver

Reference receiver for [xbotz](https://github.com/xib247/xbotz)'s owner-level **events webhook**. xbotz pushes incoming Telegram events from all of an owner's bots to one receiver URL; this receiver verifies the push, deduplicates it, and spools it durably so an agent or script can act on it — no polling.

The default receiver is a single Python file using only the standard library. Ready-to-use deployment options (systemd, Cloudflare Worker, Docker) live in [`deploy/`](deploy/) and are entirely optional.

## How it works

1. In the bot's `/webhook` menu, set a secret and point `events_webhook_url` at your receiver's `/events` endpoint.
2. For every incoming message, xbotz POSTs a JSON envelope to that URL, signed with HMAC-SHA256.
3. The receiver verifies the signature, drops duplicates by `event_id`, appends the event to a spool file, and answers `200` immediately.

One URL serves all of an owner's bots — route by `bot_id` in the envelope. Forwarding is per owner: a bot's events go to its owner's receiver only.

The forwarder times out at 5 seconds and disables the webhook after 5 consecutive non-2xx responses, so the receiver must answer fast and only return `2xx` for a verified, stored event. This receiver does both.

## Quick start (plain Python)

Prerequisites: Python 3.11+ (standard library only, nothing to install).

```bash
git clone https://github.com/xib247/xbotz-events-receiver.git
cd xbotz-events-receiver
XBOTZ_EVENTS_SECRET='<secret from /webhook>' python3 receiver.py
```

Then set `events_webhook_url` in `/webhook` to your receiver:

- Public HTTPS (reverse proxy / tunnel in front): `https://<your-host>/events`
- Private network: `http://<private-ip>:8320/events`

Check it is up:

```bash
curl http://127.0.0.1:8320/health
# {"status": "ok", "events": 0, "secret_configured": true}
```

Verified events are appended, one JSON object per line, to:

```
$XDG_STATE_HOME/xbotz-events/events.jsonl   # default ~/.local/state/xbotz-events/events.jsonl
```

with the most recent event also in `latest.json` next to it. Read the spool from your agent/script, or replace the `TODO` in `receiver.py` to act on each event as it arrives.

## Configuration

Environment variables (see [`.env.example`](.env.example)):

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `XBOTZ_EVENTS_SECRET` | yes | — | Must match `events_webhook_secret` in `/webhook`. Without it the receiver fails closed (`503`). Never commit the real value. |
| `XBOTZ_EVENTS_PORT` | no | `8320` | Listen port. |
| `XDG_STATE_HOME` | no | `~/.local/state` | Spool parent; events go to `$XDG_STATE_HOME/xbotz-events/`. |

## Payload

`POST /events` with headers `X-Xbotz-Event: <event_type>` and `X-Xbotz-Signature: sha256=<hex>` (HMAC-SHA256 of the raw body bytes, keyed with the secret). Body is a JSON envelope plus the full Pyrogram Message:

```json
{
  "event_id": "8212337682:12345",
  "bot_id": 8212337682,
  "bot_username": "xbotzpro13bot",
  "event_type": "message",
  "chat_id": -1001234567890,
  "chat_title": "Group A",
  "message_id": 12345,
  "sender_id": 5727194128,
  "sender_name": "Xi",
  "text": "hello",
  "timestamp": "2026-12-10T17:00:00Z",
  "message": { "id": 12345, "text": "hello" }
}
```

- `event_id` is `bot_id:message_id` — the deduplication key.
- `bot_id` is the routing key; `bot_username` is a convenience (`null` when unknown).
- `message` is the full Pyrogram Message serialized as JSON (metadata only, no media bytes).
- Delivery is at-least-once with no retry: if the receiver is down, events may be lost. Deduplicate by `event_id`.

## Deploy options (optional)

Everything under [`deploy/`](deploy/) is optional — plain `python3 receiver.py` above is enough. Pick one if you want it managed or serverless:

### systemd (user service)

```bash
mkdir -p ~/.config/secrets ~/.config/systemd/user
printf 'XBOTZ_EVENTS_SECRET=%s\n' '<secret from /webhook>' > ~/.config/secrets/xbotz-events-receiver.env
chmod 600 ~/.config/secrets/xbotz-events-receiver.env
cp deploy/systemd/xbotz-events-receiver.service ~/.config/systemd/user/
# edit the paths in the unit if you cloned somewhere else
systemctl --user daemon-reload
systemctl --user enable --now xbotz-events-receiver.service
curl http://127.0.0.1:8320/health
```

The unit refuses to start without a secret (`ExecStartPre` check) and restarts on failure.

### Cloudflare Worker (serverless, no server to run)

A public HTTPS URL with nothing to host; events are stored and deduplicated in KV.

```bash
cd deploy/cloudflare-worker
wrangler kv namespace create EVENTS   # paste the returned id into wrangler.toml
wrangler secret put XBOTZ_EVENTS_SECRET
wrangler deploy
# events_webhook_url = https://<your-worker>.workers.dev/events
```

### Docker

```bash
cp .env.example .env   # fill in XBOTZ_EVENTS_SECRET
docker compose -f deploy/docker/docker-compose.yml up -d --build
curl http://127.0.0.1:8320/health
```

Events persist in the `xbotz-events-state` volume.

## License

[MIT](LICENSE)
