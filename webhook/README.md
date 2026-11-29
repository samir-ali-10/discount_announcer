# Instant thumbs webhook (Cloudflare Worker)

Telegram only shows the 👍/👎 popup if something answers `answerCallbackQuery` within a few seconds. GitHub Actions polling cannot do that 24/7, so this free Worker answers every click immediately and stores the vote in KV. The poll workflow later syncs votes into `data/ratings.json`.

## One-time setup

1. Install Wrangler and log in:

```bash
npm i -g wrangler
wrangler login
```

2. Create a KV namespace and put its id into `wrangler.toml`:

```bash
wrangler kv namespace create RATINGS
```

3. Set Worker secrets (**from the `webhook/` folder** — Wrangler needs `wrangler.toml`):

```bash
cd webhook
wrangler secret put TELEGRAM_BOT_TOKEN
wrangler secret put WEBHOOK_SECRET      # A-Z a-z 0-9 _ - only (Telegram secret_token rules)
wrangler secret put SYNC_SECRET         # random string for /register and /export
```

`WEBHOOK_SECRET` / `TELEGRAM_WEBHOOK_SECRET` cannot contain `@` or other symbols — Telegram returns 400 if they do.

4. Deploy (still inside `webhook/`):

```bash
wrangler deploy
```

Note the Worker URL, e.g. `https://discount-announcer-ratings.<you>.workers.dev`.

5. Point Telegram at the Worker (from repo root, with `.env` filled):

```bash
set PYTHONPATH=src
python scripts/setup_telegram_webhook.py
```

6. Add GitHub Actions secrets:

| Secret | Value |
| --- | --- |
| `TELEGRAM_WEBHOOK_URL` | `https://…workers.dev/telegram` |
| `WEBHOOK_SYNC_SECRET` | same as Worker `SYNC_SECRET` |
| `TELEGRAM_WEBHOOK_SECRET` | same as Worker `WEBHOOK_SECRET` (for local setup script) |

After this, every thumbs click gets an immediate popup + live button counts. Ratings still land in `data/ratings.json` via the poll workflow.
