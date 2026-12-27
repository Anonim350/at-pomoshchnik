import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import asyncpg
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import ADMIN_ID, BOT_TOKEN, DATABASE_URL
from app.telegram_auth import validate_init_data

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bat-helper")
pool: Optional[asyncpg.Pool] = None
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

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
    yield
    if pool:
        await pool.close()

app = FastAPI(title="Bat-Помощник API", version="0.1.0", lifespan=lifespan)

def current_user(init_data: str):
    try:
        return validate_init_data(init_data, BOT_TOKEN)
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc))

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
        """, int(user["id"]), user.get("first_name",""), user.get("last_name"),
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
    return {"status": "ok", "database": "connected" if db_ok else "not_configured_or_unavailable"}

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
