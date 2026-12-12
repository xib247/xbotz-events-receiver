// xbotz events receiver — Cloudflare Worker (serverless, no server to run).
//
// Bindings (see wrangler.toml):
//   - KV namespace EVENTS        dedup + event spool
//   - secret XBOTZ_EVENTS_SECRET must match events_webhook_secret in /webhook
//
// Deploy:
//   wrangler kv namespace create EVENTS   # put the id in wrangler.toml
//   wrangler secret put XBOTZ_EVENTS_SECRET
//   wrangler deploy
// Then set events_webhook_url to https://<your-worker>.workers.dev/events
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") {
      return Response.json({ status: "ok", secret_configured: Boolean(env.XBOTZ_EVENTS_SECRET) });
    }
    if (request.method !== "POST" || url.pathname !== "/events") {
      return Response.json({ ok: false, error: "not found" }, { status: 404 });
    }
    if (!env.XBOTZ_EVENTS_SECRET) {
      return Response.json({ ok: false, error: "receiver not configured (no secret)" }, { status: 503 });
    }
    const body = await request.arrayBuffer();
    const signature = request.headers.get("X-Xbotz-Signature") || "";
    if (!(await verifySignature(env.XBOTZ_EVENTS_SECRET, body, signature))) {
      return Response.json({ ok: false, error: "bad signature" }, { status: 401 });
    }
    let envelope;
    try {
      envelope = JSON.parse(new TextDecoder().decode(body));
    } catch {
      return Response.json({ ok: false, error: "bad json" }, { status: 400 });
    }
    const eventId = String(envelope.event_id || "");
    if (eventId && env.EVENTS) {
      if (await env.EVENTS.get(`seen:${eventId}`)) {
        return Response.json({ ok: true, event_id: eventId, duplicate: true });
      }
      const ttl = 60 * 60 * 24 * 30; // 30 days
      await env.EVENTS.put(`event:${eventId}`, JSON.stringify(envelope), { expirationTtl: ttl });
      await env.EVENTS.put(`seen:${eventId}`, "1", { expirationTtl: ttl });
    }
    // TODO: act on the event here (wake your agent, forward to Telegram/Discord, ...).
    return Response.json({ ok: true, event_id: eventId });
  },
};

async function verifySignature(secret, body, header) {
  if (!header.startsWith("sha256=")) return false;
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const mac = await crypto.subtle.sign("HMAC", key, body);
  const expected =
    "sha256=" + [...new Uint8Array(mac)].map((b) => b.toString(16).padStart(2, "0")).join("");
  if (expected.length !== header.length) return false;
  let diff = 0;
  for (let i = 0; i < expected.length; i++) diff |= expected.charCodeAt(i) ^ header.charCodeAt(i);
  return diff === 0;
}
