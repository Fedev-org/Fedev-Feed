# Assistant proxy

Lets everyone use the Growth Wire AI assistant on FED's Anthropic account, without their own API key.

Until it is set up, the assistant still works: it gives a quick brief from the stored summaries, and anyone can paste their own Anthropic key under **AI settings** to get briefs written by Claude.

## Set up (about 10 minutes, once)

1. Create a free Cloudflare account and install Wrangler: `npm install -g wrangler`, then `wrangler login`.
2. In this folder: `wrangler deploy worker.js --name growth-wire-assistant --compatibility-date 2026-12-01`
3. Add the key: `wrangler secret put ANTHROPIC_API_KEY --name growth-wire-assistant` (a key from console.anthropic.com, ideally in its own workspace with a monthly spend limit).
4. Put the worker's address in `site/assistant.json`: `{"proxy": "https://growth-wire-assistant.<your-subdomain>.workers.dev"}` and push.

## Cost and limits

About 5,000 to 8,000 input tokens and 500 output tokens per question on Claude Opus 5.5: roughly US$0.03 to $0.05 each. The worker allows 40 questions per visitor per day (`DAILY_LIMIT`), and only accepts requests from the Growth Wire site. Set a spend limit in the Anthropic console as the hard cap.

The site is public, so anyone who finds it can use the assistant through the proxy. To limit it to FED staff, put the site behind Microsoft sign-in (Cloudflare Access with FED's Entra ID) before adding the key.
