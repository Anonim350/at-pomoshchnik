import hashlib
import hmac
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import asyncpg
import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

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
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", json=payload)
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram API rejected {method}: {data.get('description', 'unknown error')}")
        return data.get("result")


async def configure_telegram():
    if not TELEGRAM_WEBHOOK_ENABLED:
        log.info("Telegram webhook setup is disabled until TELEGRAM_WEBHOOK_ENABLED=true")
        return
    if not BOT_TOKEN or not WEBAPP_URL:
        log.warning("BOT_TOKEN or public app URL is missing; Telegram integration is disabled")
        return
    try:
        await telegram_api("setWebhook", {
            "url": f"{WEBAPP_URL}/telegram/webhook",
            "secret_token": WEBHOOK_SECRET,
            "allowed_updates": ["message", "pre_checkout_query", "my_chat_member"],
            "drop_pending_updates": False,
        })
        await telegram_api("setChatMenuButton", {
            "menu_button": {"type": "web_app", "text": "Открыть приложение", "web_app": {"url": WEBAPP_URL}}
        })
        log.info("Telegram webhook and Mini App menu button configured")
    except Exception:
        log.exception("Telegram integration setup failed; check the rotated bot token and public URL")


async def send_start_message(chat_id: int, first_name: str = ""):
    name = first_name.strip() or "друг"
    await telegram_api("sendMessage", {
        "chat_id": chat_id,
        "text": f"Привет, {name}! Это Bat-Помощник.\\n\\nОткрой приложение, чтобы управлять услугами, тарифами и активностью.",
        "reply_markup": {"inline_keyboard": [[{"text": "Открыть Bat-Помощник", "web_app": {"url": WEBAPP_URL}}]]},
    })


async def answer_pre_checkout(query: dict):
    query_id = query.get("id")
    payload = query.get("invoice_payload", "")
    user_id = (query.get("from") or {}).get("id")
    ok = False
    error_message = "Счёт не найден или уже недействителен. Создайте новый счёт."
    if pool and payload and user_id:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT telegram_id, currency, total_amount, status FROM payment_records WHERE invoice_payload=$1",
                payload,
            )
        if row and int(row["telegram_id"]) == int(user_id) and row["currency"] == query.get("currency") == "XTR" and int(row["total_amount"]) == int(query.get("total_amount", 0)) and row["status"] == "pending":
            ok = True
            error_message = ""
    await telegram_api("answerPreCheckoutQuery", {
        "pre_checkout_query_id": query_id,
        "ok": ok,
        **({"error_message": error_message} if not ok else {}),
    })


async def finalize_successful_payment(message: dict):
    payment = message.get("successful_payment") or {}
    sender = message.get("from") or {}
    telegram_id = int(sender.get("id", 0))
    payload = payment.get("invoice_payload", "")
    charge_id = payment.get("telegram_payment_charge_id", "")
    if not telegram_id or not payload or not charge_id:
        log.warning("Ignoring incomplete successful_payment update")
        return
    if payment.get("currency") != "XTR":
        log.error("Ignoring payment with unexpected currency")
        return
    async with pool.acquire() as conn:
        async with conn.transaction():
            record = await conn.fetchrow("""
                SELECT id, telegram_id, total_amount, status
                FROM payment_records WHERE invoice_payload=$1 FOR UPDATE
            """, payload)
            if not record or int(record["telegram_id"]) != telegram_id or int(record["total_amount"]) != int(payment.get("total_amount", 0)):
                log.error("Payment payload/user/amount mismatch; no subscription activated")
                return
            if record["status"] == "paid":
                return
            plan = await conn.fetchrow("""
                SELECT code, service, title, duration_hours, duration_days
                FROM subscription_plans WHERE code=$1 AND is_active=TRUE
            """, payload.split(":", 2)[1] if payload.startswith("bat:") else "")
            if not plan:
                log.error("Paid invoice refers to an unavailable plan")
                return
            await conn.execute("""
                UPDATE payment_records SET status='paid', telegram_payment_charge_id=$2, paid_at=NOW()
                WHERE id=$1
            """, record["id"], charge_id)
            sub = await conn.fetchrow("""
                INSERT INTO user_subscriptions
                  (telegram_id, plan_code, service, status, starts_at, ends_at, recurring_enabled, last_payment_id, created_at)
                VALUES
                  ($1,$2,$3,'active',NOW(),
                   CASE WHEN $4::int IS NOT NULL THEN NOW()+($4::text||' hours')::interval
                        WHEN $5::int IS NOT NULL THEN NOW()+($5::text||' days')::interval
                        ELSE NULL END,
                   FALSE,$6,NOW())
                RETURNING id
            """, telegram_id, plan["code"], plan["service"], plan["duration_hours"], plan["duration_days"], record["id"])
            await conn.execute("""
                INSERT INTO wallet_ledger (telegram_id, amount_stars, entry_type, reference, description, created_at)
                VALUES ($1,$2,'purchase',$3,$4,NOW())
                ON CONFLICT (entry_type, reference) DO NOTHING
            """, telegram_id, -int(record["total_amount"]), f"payment:{record['id']}", f"Оплата тарифа {plan['title']}")
            await conn.execute("""
                INSERT INTO activity_events (telegram_id,event_type,title,details,created_at)
                VALUES ($1,'payment','Тариф оплачен',jsonb_build_object('plan', $2::text, 'stars', $3::int, 'subscription_id', $4::bigint),NOW())
            """, telegram_id, plan["title"], int(record["total_amount"]), sub["id"])
    try:
        await telegram_api("sendMessage", {
            "chat_id": telegram_id,
            "text": "Оплата подтверждена ⭐\\nТариф активирован. Откройте Bat-Помощник, чтобы проверить статус.",
            "reply_markup": {"inline_keyboard": [[{"text": "Открыть приложение", "web_app": {"url": WEBAPP_URL}}]]},
        })
    except Exception:
        log.exception("Could not send payment confirmation message")


async def register_chat_target(update: dict):
    change = update.get("my_chat_member") or {}
    chat = change.get("chat") or {}
    actor = change.get("from") or {}
    new_member = change.get("new_chat_member") or {}
    chat_id = chat.get("id")
    owner_id = actor.get("id")
    chat_type = chat.get("type")
    status = new_member.get("status")
    if not chat_id or not owner_id or chat_type not in ("channel", "group", "supergroup"):
        return
    bot_is_admin = status in ("administrator", "creator")
    if chat_type == "channel":
        posting_ok = bot_is_admin and bool(new_member.get("can_post_messages", False))
    else:
        posting_ok = bot_is_admin and bool(new_member.get("can_send_messages", True))
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("""
                INSERT INTO app_users (telegram_id,first_name,last_name,username,created_at,updated_at)
                VALUES ($1,$2,$3,$4,NOW(),NOW())
                ON CONFLICT (telegram_id) DO UPDATE SET
                  first_name=EXCLUDED.first_name,last_name=EXCLUDED.last_name,
                  username=EXCLUDED.username,updated_at=NOW()
            """, int(owner_id), actor.get("first_name",""), actor.get("last_name"), actor.get("username"))
            await conn.execute("""
                INSERT INTO wallet_accounts (telegram_id,balance_stars,updated_at)
                VALUES ($1,0,NOW()) ON CONFLICT (telegram_id) DO NOTHING
            """, int(owner_id))
            if bot_is_admin and posting_ok:
                await conn.execute("""
                    INSERT INTO campaign_targets
                      (telegram_id,chat_id,chat_title,chat_type,bot_is_admin,posting_permission_verified,consent_verified_at,is_enabled)
                    VALUES ($1,$2,$3,$4,TRUE,TRUE,NOW(),TRUE)
                    ON CONFLICT (telegram_id,chat_id) DO UPDATE SET
                      chat_title=EXCLUDED.chat_title,chat_type=EXCLUDED.chat_type,
                      bot_is_admin=TRUE,posting_permission_verified=TRUE,
                      consent_verified_at=NOW(),is_enabled=TRUE
                """, int(owner_id), int(chat_id), chat.get("title") or chat.get("username") or str(chat_id), chat_type)
            else:
                await conn.execute("""
                    UPDATE campaign_targets SET bot_is_admin=FALSE,posting_permission_verified=FALSE,
                      is_enabled=FALSE WHERE chat_id=$1
                """, int(chat_id))


AUTO_REPLY_LAST_SENT = {}


async def process_group_auto_reply(message: dict):
    chat=message.get("chat") or {}
    sender=message.get("from") or {}
    text_value=(message.get("text") or "").strip()
    sender_id=int(sender.get("id",0) or 0)
    chat_id=int(chat.get("id",0) or 0)
    if chat.get("type") not in ("group","supergroup") or not text_value or sender.get("is_bot") or not sender_id or not chat_id:
        return
    throttle_key=(chat_id,sender_id)
    now=time.monotonic()
    if now-AUTO_REPLY_LAST_SENT.get(throttle_key,0)<30:
        return
    async with pool.acquire() as conn:
        owners=await conn.fetch("""
            SELECT ct.telegram_id,ars.mode,ars.default_reply
            FROM campaign_targets ct
            JOIN auto_reply_settings ars ON ars.telegram_id=ct.telegram_id
            WHERE ct.chat_id=$1 AND ct.is_enabled=TRUE AND ct.bot_is_admin=TRUE
              AND ct.posting_permission_verified=TRUE AND ars.enabled=TRUE
              AND ars.mode IN ('offline','busy')
              AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(COALESCE(ars.schedule_json->'selected_chat_ids','[]'::jsonb)) AS selected_chat(id) WHERE selected_chat.id=$2::text)
        """,int(chat["id"]),str(int(chat["id"])))
        # If several owners selected the same shared group, do not guess whose rules to use.
        if len(owners)!=1:
            return
        owner_id=owners[0]["telegram_id"]
        default_reply=owners[0]["default_reply"]
        rules=await conn.fetch("""
            SELECT trigger_text,reply_text,match_type FROM auto_reply_rules
            WHERE telegram_id=$1 AND is_enabled=TRUE ORDER BY priority DESC,created_at DESC
        """,owner_id)
    lowered=text_value.casefold()
    reply=None
    for rule in rules:
        trigger=rule["trigger_text"].casefold()
        matched=(lowered==trigger if rule["match_type"]=="exact" else lowered.startswith(trigger) if rule["match_type"]=="starts_with" else trigger in lowered)
        if matched:
            reply=rule["reply_text"]
            break
    if not reply:
        reply=default_reply.strip() or None
    if reply:
        await telegram_api("sendMessage",{
            "chat_id":chat_id,
            "text":reply,
            "reply_to_message_id":message.get("message_id"),
            "allow_sending_without_reply":True
        })
        AUTO_REPLY_LAST_SENT[throttle_key]=now
        if len(AUTO_REPLY_LAST_SENT)>5000:
            cutoff=now-600
            for key,last_sent in list(AUTO_REPLY_LAST_SENT.items()):
                if last_sent<cutoff:
                    AUTO_REPLY_LAST_SENT.pop(key,None)


async def handle_telegram_update(update: dict):
    if update.get("my_chat_member"):
        await register_chat_target(update)
        return
    if update.get("pre_checkout_query"):
        await answer_pre_checkout(update["pre_checkout_query"])
        return
    message = update.get("message") or {}
    payment = message.get("successful_payment")
    if payment:
        await finalize_successful_payment(message)
        return
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not chat_id:
        return
    text = (message.get("text") or "").strip()
    command = text.split(maxsplit=1)[0].split("@", 1)[0].lower() if text else ""
    if command in ("/start", "/help"):
        await send_start_message(chat_id, (message.get("from") or {}).get("first_name", ""))
    elif text and chat.get("type") == "private":
        await telegram_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Для работы с функциями Bat-Помощника откройте приложение кнопкой ниже или через меню Telegram.",
            "reply_markup": {"inline_keyboard": [[{"text": "Открыть приложение", "web_app": {"url": WEBAPP_URL}}]]},
        })
    elif text:
        await process_group_auto_reply(message)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool
    if DATABASE_URL:
        try:
            pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5, command_timeout=15)
            log.info("Database connection pool initialized")
        except Exception:
            log.exception("Database connection failed")
    else:
        log.warning("DATABASE_URL is not configured")
    await configure_telegram()
    yield
    if pool:
        await pool.close()


app = FastAPI(title="Bat-Помощник API", version="0.3.0", lifespan=lifespan)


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
        """, int(user["id"]), user.get("first_name", ""), user.get("last_name"), user.get("username"), user.get("photo_url"))
        await conn.execute("""
            INSERT INTO wallet_accounts (telegram_id, balance_stars, updated_at)
            VALUES ($1, 0, NOW()) ON CONFLICT (telegram_id) DO NOTHING
        """, int(user["id"]))
        row = await conn.fetchrow("""
            SELECT telegram_id, first_name, last_name, username, photo_url, language_code, is_blocked
            FROM app_users WHERE telegram_id=$1
        """, int(user["id"]))
        if row["is_blocked"]:
            raise HTTPException(status_code=403, detail="Доступ к приложению ограничен администратором")
        return dict(row)


class InvoiceRequest(BaseModel):
    plan_code: str


class PromoRedeemRequest(BaseModel):
    code: str


@app.post("/api/promos/redeem")
async def redeem_promo(body: PromoRedeemRequest, x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    code=body.code.strip().upper()
    if not code or len(code)>40:
        raise HTTPException(status_code=400,detail="Введите корректный промокод")
    async with pool.acquire() as conn:
        async with conn.transaction():
            promo=await conn.fetchrow("SELECT code,bonus_stars,max_uses,uses_count,expires_at,is_active FROM promo_codes WHERE code=$1 FOR UPDATE",code)
            if not promo or not promo["is_active"]:
                raise HTTPException(status_code=404,detail="Промокод не найден или отключён")
            if promo["expires_at"] and promo["expires_at"]<=__import__("datetime").datetime.now(__import__("datetime").timezone.utc):
                raise HTTPException(status_code=400,detail="Срок действия промокода истёк")
            if promo["max_uses"] is not None and promo["uses_count"]>=promo["max_uses"]:
                raise HTTPException(status_code=400,detail="Лимит использований промокода исчерпан")
            already=await conn.fetchval("SELECT 1 FROM promo_redemptions WHERE code=$1 AND telegram_id=$2",code,user["telegram_id"])
            if already:
                raise HTTPException(status_code=409,detail="Вы уже использовали этот промокод")
            await conn.execute("INSERT INTO promo_redemptions(code,telegram_id) VALUES($1,$2)",code,user["telegram_id"])
            await conn.execute("UPDATE promo_codes SET uses_count=uses_count+1 WHERE code=$1",code)
            await conn.execute("UPDATE wallet_accounts SET balance_stars=balance_stars+$2,updated_at=NOW() WHERE telegram_id=$1",user["telegram_id"],int(promo["bonus_stars"]))
            await conn.execute("""
                INSERT INTO wallet_ledger (telegram_id,amount_stars,entry_type,reference,description)
                VALUES ($1,$2,'promo_bonus',$3,$4)
            """,user["telegram_id"],int(promo["bonus_stars"]),f"promo:{code}:{user['telegram_id']}",f"Промокод {code}")
            await conn.execute("""
                INSERT INTO activity_events (telegram_id,event_type,title,details)
                VALUES ($1,'promo','Промокод активирован',jsonb_build_object('code',$2::text,'bonus_stars',$3::int))
            """,user["telegram_id"],code,int(promo["bonus_stars"]))
    return {"ok":True,"code":code,"bonus_stars":int(promo["bonus_stars"])}


class CampaignCreateRequest(BaseModel):
    title: str
    message_text: str
    button_label: Optional[str] = None
    button_url: Optional[str] = None


@app.get("/api/campaigns")
async def list_campaigns(x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    async with pool.acquire() as conn:
        rows=await conn.fetch("""
            SELECT id,title,message_text,status,starts_at,ends_at,created_at
            FROM campaigns WHERE telegram_id=$1 ORDER BY created_at DESC LIMIT 50
        """,user["telegram_id"])
    return [dict(x) for x in rows]


@app.post("/api/campaigns")
async def create_campaign(body: CampaignCreateRequest, x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    title=body.title.strip()
    message_text=body.message_text.strip()
    if not title or len(title)>120 or not message_text or len(message_text)>4000:
        raise HTTPException(status_code=400,detail="Название до 120 символов, текст от 1 до 4000 символов")
    if body.button_label and (not body.button_url or not body.button_url.startswith(("https://","http://"))):
        raise HTTPException(status_code=400,detail="Для кнопки укажите корректную ссылку http или https")
    if body.button_url and not body.button_label:
        raise HTTPException(status_code=400,detail="Для ссылки укажите подпись кнопки")
    async with pool.acquire() as conn:
        row=await conn.fetchrow("""
            INSERT INTO campaigns (telegram_id,title,message_text,button_label,button_url,status,created_at,updated_at)
            VALUES ($1,$2,$3,$4,$5,'draft',NOW(),NOW()) RETURNING id,title,status,created_at
        """,user["telegram_id"],title,message_text,body.button_label,body.button_url)
        await conn.execute("""
            INSERT INTO activity_events (telegram_id,event_type,title,details)
            VALUES ($1,'campaign','Черновик рекламной кампании создан',jsonb_build_object('campaign_id',$2::bigint))
        """,user["telegram_id"],row["id"])
    return dict(row)


@app.get("/api/campaign-targets")
async def list_campaign_targets(x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    async with pool.acquire() as conn:
        rows=await conn.fetch("""
            SELECT id,chat_id,chat_title,chat_type,bot_is_admin,posting_permission_verified,is_enabled,consent_verified_at
            FROM campaign_targets WHERE telegram_id=$1 ORDER BY created_at DESC
        """,user["telegram_id"])
    return [dict(x) for x in rows]


class AutoReplySettingsRequest(BaseModel):
    enabled: bool = False
    mode: str = "offline"
    default_reply: str = ""
    timezone: str = "Europe/Berlin"
    selected_chat_ids: list[int] = []


class AutoReplyRuleRequest(BaseModel):
    trigger_text: str
    reply_text: str
    match_type: str = "contains"
    priority: int = 0


@app.get("/api/auto-reply/chats")
async def list_auto_reply_chats(x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    async with pool.acquire() as conn:
        rows=await conn.fetch("""
            SELECT chat_id,chat_title,chat_type,bot_is_admin,posting_permission_verified,is_enabled
            FROM campaign_targets
            WHERE telegram_id=$1 AND is_enabled=TRUE AND bot_is_admin=TRUE
              AND posting_permission_verified=TRUE
            ORDER BY chat_title
        """,user["telegram_id"])
    return [dict(row) for row in rows]


@app.get("/api/auto-reply/settings")
async def get_auto_reply_settings(x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    async with pool.acquire() as conn:
        row=await conn.fetchrow("SELECT enabled,mode,default_reply,timezone,schedule_json FROM auto_reply_settings WHERE telegram_id=$1",user["telegram_id"])
    if not row:
        return {"enabled":False,"mode":"offline","default_reply":"","timezone":"Europe/Berlin","selected_chat_ids":[]}
    result=dict(row)
    schedule_data=result.get("schedule_json") or {}
    if isinstance(schedule_data,str):
        try:
            schedule_data=json.loads(schedule_data)
        except (TypeError,ValueError):
            schedule_data={}
    result["selected_chat_ids"]=schedule_data.get("selected_chat_ids",[]) if isinstance(schedule_data,dict) else []
    return result


@app.put("/api/auto-reply/settings")
async def update_auto_reply_settings(body: AutoReplySettingsRequest, x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    if body.mode not in ("offline","busy","scheduled") or len(body.default_reply)>1000 or len(body.timezone)>64 or len(body.selected_chat_ids)>100:
        raise HTTPException(status_code=400,detail="Некорректные настройки автоответов")
    async with pool.acquire() as conn:
        allowed=await conn.fetch("""
            SELECT chat_id FROM campaign_targets
            WHERE telegram_id=$1 AND is_enabled=TRUE AND bot_is_admin=TRUE
              AND posting_permission_verified=TRUE
        """,user["telegram_id"])
        allowed_ids={int(row["chat_id"]) for row in allowed}
        if any(int(chat_id) not in allowed_ids for chat_id in body.selected_chat_ids):
            raise HTTPException(status_code=400,detail="Выбран чат, который не подключён или не подтверждён")
        schedule_json=json.dumps({"selected_chat_ids":[int(x) for x in body.selected_chat_ids]})
        row=await conn.fetchrow("""
            INSERT INTO auto_reply_settings (telegram_id,enabled,mode,default_reply,timezone,schedule_json,updated_at)
            VALUES ($1,$2,$3,$4,$5,$6::jsonb,NOW())
            ON CONFLICT (telegram_id) DO UPDATE SET
              enabled=EXCLUDED.enabled,mode=EXCLUDED.mode,default_reply=EXCLUDED.default_reply,
              timezone=EXCLUDED.timezone,schedule_json=EXCLUDED.schedule_json,updated_at=NOW()
            RETURNING enabled,mode,default_reply,timezone,schedule_json
        """,user["telegram_id"],body.enabled,body.mode,body.default_reply,body.timezone,schedule_json)
    result=dict(row)
    result["selected_chat_ids"]=[int(x) for x in body.selected_chat_ids]
    return result


@app.get("/api/auto-reply/rules")
async def list_auto_reply_rules(x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    async with pool.acquire() as conn:
        rows=await conn.fetch("""
            SELECT id,trigger_text,reply_text,match_type,priority,is_enabled,created_at
            FROM auto_reply_rules WHERE telegram_id=$1 ORDER BY priority DESC,created_at DESC
        """,user["telegram_id"])
    return [dict(x) for x in rows]


@app.post("/api/auto-reply/rules")
async def create_auto_reply_rule(body: AutoReplyRuleRequest, x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    trigger=body.trigger_text.strip()
    reply=body.reply_text.strip()
    if not trigger or len(trigger)>300 or not reply or len(reply)>1000 or body.match_type not in ("exact","contains","starts_with"):
        raise HTTPException(status_code=400,detail="Проверьте условие и текст ответа")
    async with pool.acquire() as conn:
        count=await conn.fetchval("SELECT COUNT(*) FROM auto_reply_rules WHERE telegram_id=$1",user["telegram_id"])
        if count>=50:
            raise HTTPException(status_code=400,detail="Достигнут лимит в 50 правил")
        row=await conn.fetchrow("""
            INSERT INTO auto_reply_rules (telegram_id,trigger_text,reply_text,match_type,priority)
            VALUES ($1,$2,$3,$4,$5)
            RETURNING id,trigger_text,reply_text,match_type,priority,is_enabled,created_at
        """,user["telegram_id"],trigger,reply,body.match_type,max(-100,min(body.priority,100)))
    return dict(row)


@app.delete("/api/auto-reply/rules/{rule_id}")
async def delete_auto_reply_rule(rule_id: int, x_telegram_init_data: str = Header(default="")):
    tg_user=current_user(x_telegram_init_data)
    user=await ensure_user(tg_user)
    async with pool.acquire() as conn:
        result=await conn.execute("DELETE FROM auto_reply_rules WHERE id=$1 AND telegram_id=$2",rule_id,user["telegram_id"])
    if result.endswith("0"):
        raise HTTPException(status_code=404,detail="Правило не найдено")
    return {"ok":True}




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
        # Telegram retries failed webhook deliveries. Never acknowledge a payment update
        # unless its database transaction completed successfully.
        if update.get("pre_checkout_query") or (update.get("message") or {}).get("successful_payment"):
            raise HTTPException(status_code=500, detail="Payment update processing failed")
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


@app.post("/api/payments/invoice")
async def create_payment_invoice(body: InvoiceRequest, x_telegram_init_data: str = Header(default="")):
    tg_user = current_user(x_telegram_init_data)
    user = await ensure_user(tg_user)
    require_pool()
    async with pool.acquire() as conn:
        plan = await conn.fetchrow("""
            SELECT code, service, title, price_stars FROM subscription_plans
            WHERE code=$1 AND is_active=TRUE
        """, body.plan_code)
        if not plan:
            raise HTTPException(status_code=404, detail="Тариф не найден или отключён")
        payload = f"bat:{plan['code']}:{uuid.uuid4().hex}"
        await conn.execute("""
            INSERT INTO payment_records (telegram_id,invoice_payload,currency,total_amount,status,created_at)
            VALUES ($1,$2,'XTR',$3,'pending',NOW())
        """, user["telegram_id"], payload, int(plan["price_stars"]))
    try:
        invoice_url = await telegram_api("createInvoiceLink", {
            "title": f"Bat-Помощник: {plan['title']}",
            "description": f"Оплата услуги: {plan['title']}. Сервис: {plan['service']}.",
            "payload": payload,
            "currency": "XTR",
            "prices": [{"label": str(plan["title"]), "amount": int(plan["price_stars"])}],
        })
    except Exception as exc:
        async with pool.acquire() as conn:
            await conn.execute("UPDATE payment_records SET status='failed' WHERE invoice_payload=$1 AND status='pending'", payload)
        log.exception("Could not create Telegram Stars invoice")
        raise HTTPException(status_code=502, detail="Telegram не смог создать счёт. Проверьте подключение бота и повторите позже.") from exc
    return {"invoice_url": invoice_url, "currency": "XTR", "amount": int(plan["price_stars"])}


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


class AdminBlockRequest(BaseModel):
    blocked: bool


class AdminPlanStatusRequest(BaseModel):
    active: bool


class AdminPromoRequest(BaseModel):
    code: str
    bonus_stars: int
    max_uses: Optional[int] = None


async def require_admin(init_data: str):
    require_pool()
    tg_user = current_user(init_data)
    if not ADMIN_ID or str(tg_user.get("id")) != ADMIN_ID:
        raise HTTPException(status_code=403, detail="Доступ только для администратора")
    return int(tg_user["id"])


async def audit_admin(conn, admin_id: int, action: str, target_id=None, details=None):
    await conn.execute("""
        INSERT INTO admin_audit_log (admin_telegram_id, action, target_telegram_id, details)
        VALUES ($1,$2,$3,$4::jsonb)
    """, admin_id, action, target_id, json.dumps(details or {}, ensure_ascii=False))


@app.get("/api/admin/overview")
async def admin_overview(x_telegram_init_data: str = Header(default="")):
    admin_id = await require_admin(x_telegram_init_data)
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT
              (SELECT COUNT(*) FROM app_users) AS users_total,
              (SELECT COUNT(*) FROM app_users WHERE created_at >= NOW()-INTERVAL '7 days') AS users_week,
              (SELECT COUNT(*) FROM user_subscriptions WHERE status='active' AND (ends_at IS NULL OR ends_at>NOW())) AS subscriptions_active,
              (SELECT COUNT(*) FROM payment_records WHERE status='paid') AS payments_paid,
              (SELECT COALESCE(SUM(total_amount),0) FROM payment_records WHERE status='paid') AS stars_revenue,
              (SELECT COUNT(*) FROM campaigns) AS campaigns_total
        """)
        await audit_admin(conn, admin_id, "admin_overview_view")
    return dict(row)


@app.get("/api/admin/users")
async def admin_users(q: str = "", limit: int = 50, x_telegram_init_data: str = Header(default="")):
    await require_admin(x_telegram_init_data)
    term = q.strip()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT u.telegram_id,u.username,u.first_name,u.last_name,u.is_blocked,u.created_at,
                   COALESCE(w.balance_stars,0) AS balance_stars
            FROM app_users u LEFT JOIN wallet_accounts w USING(telegram_id)
            WHERE ($1='' OR u.username ILIKE '%'||$1||'%' OR u.first_name ILIKE '%'||$1||'%' OR u.telegram_id::text=$1)
            ORDER BY u.created_at DESC LIMIT $2
        """, term, max(1,min(limit,100)))
    return [dict(x) for x in rows]


@app.get("/api/admin/payments")
async def admin_payments(limit: int = 50, x_telegram_init_data: str = Header(default="")):
    await require_admin(x_telegram_init_data)
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT p.id,p.telegram_id,p.total_amount,p.currency,p.status,p.created_at,p.paid_at,
                   u.username,u.first_name
            FROM payment_records p JOIN app_users u USING(telegram_id)
            ORDER BY p.created_at DESC LIMIT $1
        """, max(1,min(limit,100)))
    return [dict(x) for x in rows]


@app.get("/api/admin/subscriptions")
async def admin_subscriptions(limit: int = 50, x_telegram_init_data: str = Header(default="")):
    await require_admin(x_telegram_init_data)
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT s.id,s.telegram_id,s.plan_code,s.service,s.status,s.starts_at,s.ends_at,
                   u.username,u.first_name,p.title AS plan_title
            FROM user_subscriptions s JOIN app_users u USING(telegram_id)
            LEFT JOIN subscription_plans p ON p.code=s.plan_code
            ORDER BY s.created_at DESC LIMIT $1
        """, max(1,min(limit,100)))
    return [dict(x) for x in rows]


@app.get("/api/admin/plans")
async def admin_plans(x_telegram_init_data: str = Header(default="")):
    await require_admin(x_telegram_init_data)
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT code,service,title,price_stars,duration_hours,duration_days,is_active,sort_order FROM subscription_plans ORDER BY service,sort_order")
    return [dict(x) for x in rows]


@app.get("/api/admin/promos")
async def admin_promos(x_telegram_init_data: str = Header(default="")):
    await require_admin(x_telegram_init_data)
    async with pool.acquire() as conn:
        rows=await conn.fetch("""
            SELECT code,bonus_stars,max_uses,uses_count,expires_at,is_active,created_at
            FROM promo_codes ORDER BY created_at DESC LIMIT 100
        """)
    return [dict(x) for x in rows]


@app.post("/api/admin/users/{telegram_id}/block")
async def admin_block_user(telegram_id: int, body: AdminBlockRequest, x_telegram_init_data: str = Header(default="")):
    admin_id = await require_admin(x_telegram_init_data)
    async with pool.acquire() as conn:
        async with conn.transaction():
            result = await conn.execute("""
                UPDATE app_users SET is_blocked=$2, blocked_at=CASE WHEN $2 THEN NOW() ELSE NULL END, updated_at=NOW()
                WHERE telegram_id=$1
            """, telegram_id, body.blocked)
            if result.endswith("0"):
                raise HTTPException(status_code=404, detail="Пользователь не найден")
            await audit_admin(conn, admin_id, "user_blocked" if body.blocked else "user_unblocked", telegram_id)
    return {"ok": True, "telegram_id": telegram_id, "is_blocked": body.blocked}


@app.post("/api/admin/plans/{code}/status")
async def admin_plan_status(code: str, body: AdminPlanStatusRequest, x_telegram_init_data: str = Header(default="")):
    admin_id = await require_admin(x_telegram_init_data)
    async with pool.acquire() as conn:
        async with conn.transaction():
            result = await conn.execute("UPDATE subscription_plans SET is_active=$2 WHERE code=$1", code, body.active)
            if result.endswith("0"):
                raise HTTPException(status_code=404, detail="Тариф не найден")
            await audit_admin(conn, admin_id, "plan_status_changed", details={"plan_code": code, "active": body.active})
    return {"ok": True, "code": code, "is_active": body.active}


@app.post("/api/admin/promos")
async def admin_create_promo(body: AdminPromoRequest, x_telegram_init_data: str = Header(default="")):
    admin_id = await require_admin(x_telegram_init_data)
    code = body.code.strip().upper()
    if not code or len(code)>40 or body.bonus_stars<1 or (body.max_uses is not None and body.max_uses<1):
        raise HTTPException(status_code=400, detail="Проверьте код, бонус и лимит использований")
    async with pool.acquire() as conn:
        async with conn.transaction():
            try:
                await conn.execute("INSERT INTO promo_codes(code,bonus_stars,max_uses) VALUES($1,$2,$3)", code, body.bonus_stars, body.max_uses)
            except asyncpg.UniqueViolationError:
                raise HTTPException(status_code=409, detail="Такой промокод уже существует")
            await audit_admin(conn, admin_id, "promo_created", details={"code":code,"bonus_stars":body.bonus_stars,"max_uses":body.max_uses})
    return {"ok": True, "code": code}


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
