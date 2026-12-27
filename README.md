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
- [ ] Telegram bot launch command and Web App menu button
- [ ] Telegram Stars invoices and verified payment callbacks
- [ ] Admin dashboard and moderation tools
- [ ] Campaign scheduling and delivery to explicitly authorized chats
- [ ] Auto-reply rules and event processing

Features marked incomplete are not active yet. No real payment is charged and no messages are sent by this foundation build.

## Stack

- Frontend: Vite, vanilla JavaScript, CSS
- Backend: Python 3.12, FastAPI, asyncpg
- Database: Neon PostgreSQL
- Hosting: Render Blueprint

## Required environment variables

Set these in the Render service's Environment page. Never commit them to Git:

- `DATABASE_URL`: Neon connection string for the `bathelper` database.
- `BOT_TOKEN`: token of the dedicated Telegram bot that will own this Mini App.
- `ADMIN_ID`: numeric Telegram ID of the administrator.
- `APP_ENV`: `production` (already set by the Blueprint).

Do not send bot tokens or database passwords in chat. Store them only in the hosting provider's secret environment settings.

## Local development

```bash
pip install -r requirements.txt
cd frontend && npm install && npm run build
cd ..
uvicorn app.main:app --reload
```

For local API authentication, configure the environment variables before starting the server.

## Deployment

The Render Blueprint is in `render.yaml`. Review the planned resources before applying the first sync. The current Blueprint creates only a free web service; a continuously running background worker is deferred because Render worker compute is paid.

## Security notes

- The backend verifies Telegram Web App `initData` with the bot token.
- Administrator authorization uses the numeric Telegram ID, not a username.
- Wallet balance must only be changed through a future server-side ledger/payment flow.
- Telegram Stars payments must be verified from Telegram's successful payment update before any service activation.
- Campaign delivery must be restricted to chats/channels where the bot has been explicitly added and granted the required permissions.
