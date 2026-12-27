import hashlib
import hmac
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import asyncpg
import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import ADMIN_ID, BOT_TOKEN, DATABASE_URL, PUBLIC_BASE_URL, TELEGRAM_WEBHOOK_ENABLED
from app.telegram_auth import validate_init_data

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bat-helper")
pool: Optional[asyncpg.Pool] = None
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
WEBAPP_URL = PUBLIC_BASE_URL.rstrip("/") if PUBLIC_BASE_URL else ""
WEBHOOK_SECRET = hashlib.sha256(("bat-pomoshchnik:" + BOT_TOKEN).encode()).hexdigest() if BOT_TOKEN else ""


async def telegram_api(method: str, payload: dict):
    if not BOT_TOKEN:
        raise RuntimeError("Telegram bot token is not configured")
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram API rejected {method}")
        return data.get("result")


async def configure_telegram():
    if not TELEGRAM_WEBHOOK_ENABLED:
        log.info("Telegram webhook setup is disabled until TELEGRAM_WEBHOOK_ENABLED=true")
        return
    if not BOT_TOKEN:
        log.warning("BOT_TOKEN is not configured; Telegram bot integration is disabled")
        return
    if not WEBAPP_URL:
        log.warning("RENDER_EXTERNAL_URL/PUBLIC_BASE_URL is missing; Telegram webhook is not configured")
        return
    webhook_url = f"{WEBAPP_URL}/telegram/webhook"
    try:
        await telegram_api("setWebhook", {
            "url": webhook_url,
            "secret_token": WEBHOOK_SECRET,
            "allowed_updates": ["message"],
            "drop_pending_updates": False,
        })
        await telegram_api("setChatMenuButton", {
            "menu_button": {
                "type": "web_app",
                "text": "Открыть приложение",
                "web_app": {"url": WEBAPP_URL},
            }
        })
        log.info("Telegram webhook and Mini App menu button configured")
    except Exception:
        log.exception("Telegram integration setup failed; check bot token and public URL")


async def send_start_message(chat_id: int, first_name: str = ""):
    name = first_name.strip() or "друг"
    await telegram_api("sendMessage", {
        "chat_id": chat_id,
        "text": (
            f"Привет, {name}! Это Bat-Помощник.\n\n"
            "Открой приложение, чтобы управлять услугами, подписками и активностью."
        ),
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "Открыть Bat-Помощник", "web_app": {"url": WEBAPP_URL}}
            ]]
        },
    })


async def handle_telegram_update(update: dict):
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not chat_id:
        return
    text = (message.get("text") or "").strip()
    if text.split(maxsplit=1)[0].split("@", 1)[0].lower() in ("/start", "/help") if text else False:
        await send_start_message(chat_id, (message.get("from") or {}).get("first_name", ""))
    elif text:
        await telegram_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Для работы с функциями Bat-Помощника открой приложение кнопкой ниже или через меню Telegram.",
            "reply_markup": {
                "inline_keyboard": [[
                    {"text": "Открыть приложение", "web_app": {"url": WEBAPP_URL}}
                ]]
            },
        })


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool
    if DATABASE_URL:
        try:
            pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5, command_timeout=10)
            log.info("Database connection pool initialized")
        except Exception:
            log.exception("Database connection failed")
    else:
        log.warning("DATABASE_URL is not configured")
    await configure_telegram()
    yield
    if pool:
        await pool.close()


app = FastAPI(title="Bat-Помощник API", version="0.2.0", lifespan=lifespan)


def current_user(init_data: str):
    try:
        return validate_init_data(init_data, BOT_TOKEN)
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid Telegram authentication data")


def require_pool():
    if not pool:
        raise HTTPException(status_code=503, detail="Database is not configured or unavailable")


async def ensure_user(user: dict):
    require_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO app_users (telegram_id, first_name, last_name, username, photo_url, created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, NOW(), NOW())
            ON CONFLICT (telegram_id) DO UPDATE SET
              first_name=EXCLUDED.first_name, last_name=EXCLUDED.last_name,
              username=EXCLUDED.username, photo_url=EXCLUDED.photo_url, updated_at=NOW()
        """, int(user["id"]), user.get("first_name", ""), user.get("last_name"),
             user.get("username"), user.get("photo_url"))
        await conn.execute("""
            INSERT INTO wallet_accounts (telegram_id, balance_stars, updated_at)
            VALUES ($1, 0, NOW()) ON CONFLICT (telegram_id) DO NOTHING
        """, int(user["id"]))
        row = await conn.fetchrow("""
            SELECT telegram_id, first_name, last_name, username, photo_url, language_code
            FROM app_users WHERE telegram_id=$1
        """, int(user["id"]))
        return dict(row)


@app.get("/health")
async def health():
    db_ok = False
    if pool:
        try:
            async with pool.acquire() as conn:
                await conn.fetchval("SELECT 1")
            db_ok = True
        except Exception:
            pass
    return {
        "status": "ok",
        "database": "connected" if db_ok else "not_configured_or_unavailable",
        "telegram": "configured" if TELEGRAM_WEBHOOK_ENABLED and BOT_TOKEN and WEBAPP_URL else "disabled_or_not_configured",
    }


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request, x_telegram_bot_api_secret_token: str = Header(default="")):
    if not WEBHOOK_SECRET or not hmac.compare_digest(x_telegram_bot_api_secret_token, WEBHOOK_SECRET):
        raise HTTPException(status_code=403, detail="Forbidden")
    update = await request.json()
    try:
        await handle_telegram_update(update)
    except Exception:
        log.exception("Failed to process Telegram update")
    return {"ok": True}


@app.get("/api/me")
async def me(x_telegram_init_data: str = Header(default="")):
    tg_user = current_user(x_telegram_init_data)
    user = await ensure_user(tg_user)
    async with pool.acquire() as conn:
        wallet = await conn.fetchrow("SELECT balance_stars FROM wallet_accounts WHERE telegram_id=$1", user["telegram_id"])
        subs = await conn.fetch("""
            SELECT s.id, s.status, s.starts_at, s.ends_at, p.title AS plan_title, s.service
            FROM user_subscriptions s LEFT JOIN subscription_plans p ON p.code=s.plan_code
            WHERE s.telegram_id=$1 ORDER BY s.created_at DESC LIMIT 10
        """, user["telegram_id"])
    user["is_admin"] = bool(ADMIN_ID and str(tg_user["id"]) == ADMIN_ID)
    user["balance"] = int(wallet["balance_stars"]) if wallet else 0
    user["subscriptions"] = [dict(x) for x in subs]
    return user


@app.get("/api/plans")
async def plans():
    require_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT code, service, title, price_stars, duration_hours, duration_days
            FROM subscription_plans WHERE is_active=TRUE ORDER BY service, sort_order
        """)
    return [dict(r) for r in rows]


@app.get("/api/activity")
async def activity(x_telegram_init_data: str = Header(default=""), limit: int = 30):
    tg_user = current_user(x_telegram_init_data)
    user = await ensure_user(tg_user)
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, event_type, title, details, created_at
            FROM activity_events WHERE telegram_id=$1 ORDER BY created_at DESC LIMIT $2
        """, user["telegram_id"], max(1, min(limit, 100)))
    return [dict(r) for r in rows]


@app.get("/api/admin/check")
async def admin_check(x_telegram_init_data: str = Header(default="")):
    tg_user = current_user(x_telegram_init_data)
    return {"is_admin": bool(ADMIN_ID and str(tg_user["id"]) == ADMIN_ID)}


if STATIC_DIR.exists():
    assets = STATIC_DIR / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{full_path:path}")
    async def frontend(full_path: str):
        candidate = STATIC_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        index = STATIC_DIR / "index.html"
        if index.exists():
            return FileResponse(index)
        raise HTTPException(status_code=404, detail="Frontend build not found")
