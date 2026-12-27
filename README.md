# Bat-Помощник

Telegram Mini App foundation: mobile-first Silver Liquid Glass UI, FastAPI backend, Telegram Web App authentication and Neon PostgreSQL.

## Current stage

- [x] Repository and automated validation workflow
- [x] Neon PostgreSQL database and initial application tables
- [x] Telegram `initData` signature validation
- [x] User profile and wallet initialization API
- [x] Subscription-plan and activity read APIs
- [x] Mobile-first frontend shell
- [x] Render Blueprint (free web service)
- [x] Telegram webhook registration, /start and /help handlers
- [x] Telegram global menu button opening the Mini App
- [ ] Telegram Stars invoices and verified payment callbacks
- [ ] Admin dashboard and moderation tools
- [ ] Campaign scheduling and delivery to explicitly authorized chats
- [ ] Auto-reply rules and event processing

Features marked incomplete are not active yet. No real payment is charged and no campaign messages are sent by this foundation build.

## Stack

- Frontend: Vite, vanilla JavaScript, CSS
- Backend: Python 3.12, FastAPI, asyncpg, httpx
- Database: Neon PostgreSQL
- Hosting: Render Blueprint

## Required environment variables

Set these in the Render service's Environment page. Never commit them to Git:

- `DATABASE_URL`: Neon connection string for the `bathelper` database.
- `BOT_TOKEN`: token of the dedicated Telegram bot that will own this Mini App.
- `ADMIN_ID`: numeric Telegram ID of the administrator.
- `RENDER_EXTERNAL_URL`: supplied automatically by Render. For other hosts, set `PUBLIC_BASE_URL` to the public HTTPS app URL.
- `TELEGRAM_WEBHOOK_ENABLED`: set to `true` only after replacing any exposed bot token in BotFather and updating `BOT_TOKEN` in Render.
- `APP_ENV`: `production`.

Do not send bot tokens or database passwords in chat. Store them only in the hosting provider's secret environment settings. If a token has been exposed, revoke it with BotFather and replace it in Render before relying on the bot integration.

## Telegram integration

When `TELEGRAM_WEBHOOK_ENABLED=true`, the app registers its HTTPS webhook using Telegram's `secret_token` header validation and configures the global Bot Menu Button as a Web App. The bot responds to `/start` and `/help` with an Open App button. It uses the same public URL as the deployed Mini App.

## Local development

```bash
pip install -r requirements.txt
cd frontend && npm install && npm run build
cd ..
uvicorn app.main:app --reload
```

For local Telegram integration, set `PUBLIC_BASE_URL` to a public HTTPS tunnel URL before starting the server.

## Deployment

The Render Blueprint is in `render.yaml`. The current Blueprint creates only a free web service. A continuously running background worker is deferred because Render worker compute is paid.

## Security notes

- The backend verifies Telegram Web App `initData` with the bot token.
- Webhook updates are validated using Telegram's `X-Telegram-Bot-Api-Secret-Token` header.
- Administrator authorization uses the numeric Telegram ID, not a username.
- Wallet balance must only be changed through a future server-side ledger/payment flow.
- Telegram Stars payments must be verified from Telegram's successful payment update before any service activation.
- Campaign delivery must be restricted to chats/channels where the bot has been explicitly added and granted the required permissions.
