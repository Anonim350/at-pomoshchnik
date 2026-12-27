import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

def validate_init_data(init_data: str, bot_token: str, max_age_seconds: int = 86400) -> dict:
    if not init_data or not bot_token:
        raise ValueError("Telegram authentication is not configured")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise ValueError("Missing Telegram signature")
    auth_date = int(pairs.get("auth_date", "0"))
    if auth_date <= 0 or time.time() - auth_date > max_age_seconds or auth_date > time.time() + 60:
        raise ValueError("Telegram session expired")
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calculated = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated, received_hash):
        raise ValueError("Invalid Telegram signature")
    user_raw = pairs.get("user")
    if not user_raw:
        raise ValueError("Telegram user is missing")
    user = json.loads(user_raw)
    if not user.get("id"):
        raise ValueError("Invalid Telegram user")
    return user
