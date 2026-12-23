// Growth Wire assistant proxy (Cloudflare Worker).
// Holds FED's Anthropic API key so staff can use the assistant without their own key.
// Secrets/vars: ANTHROPIC_API_KEY (secret), ALLOWED_ORIGIN (e.g. https://fedev-org.github.io), DAILY_LIMIT (per visitor, default 40).
// The page sends the same request body it would send to Anthropic; this worker fixes the model and caps its size.

const MODEL = "claude-opus-5-5";
const seen = new Map(); // visitor -> {day, n}; per instance only, a light brake rather than a hard quota

export default {
  async fetch(req, env) {
    const origin = req.headers.get("Origin") || "";
    const allowed = env.ALLOWED_ORIGIN || "https://fedev-org.github.io";
    const cors = { "Access-Control-Allow-Origin": allowed, "Access-Control-Allow-Headers": "content-type, anthropic-version, anthropic-beta", "Access-Control-Allow-Methods": "POST, OPTIONS", "Vary": "Origin" };
    if (req.method === "OPTIONS") return new Response(null, { headers: cors });
    if (req.method !== "POST" || origin !== allowed) return new Response("Not allowed", { status: 403, headers: cors });

    const ip = req.headers.get("CF-Connecting-IP") || "?";
    const day = new Date().toISOString().slice(0, 10);
    const s = seen.get(ip);
    const n = s && s.day === day ? s.n + 1 : 1;
    seen.set(ip, { day, n });
    if (n > Number(env.DAILY_LIMIT || 40)) return json({ error: { message: "Daily limit reached. Try again tomorrow." } }, 429, cors);

    let body;
    try { body = await req.json() } catch (e) { return json({ error: { message: "Bad request" } }, 400, cors) }
    const out = {
      model: MODEL,
      max_tokens: Math.min(Number(body.max_tokens) || 4000, 4000),
      stream: true,
      system: String(body.system || "").slice(0, 4000),
      messages: Array.isArray(body.messages) ? body.messages.slice(-6) : [],
      output_config: { effort: "low" },
      fallbacks: "default",
    };
    if (JSON.stringify(out.messages).length > 120000) return json({ error: { message: "Request too large" } }, 413, cors);

    const r = await fetch("https://api.anthropic.com/v1/messages", {
      method: "POST",
      headers: { "content-type": "application/json", "x-api-key": env.ANTHROPIC_API_KEY, "anthropic-version": "2026-10-21", "anthropic-beta": "server-side-fallback-2026-07-01" },
      body: JSON.stringify(out),
    });
    return new Response(r.body, { status: r.status, headers: { ...cors, "content-type": r.headers.get("content-type") || "text/event-stream" } });
  },
};
const json = (o, status, cors) => new Response(JSON.stringify(o), { status, headers: { ...cors, "content-type": "application/json" } });
