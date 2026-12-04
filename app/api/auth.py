import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import parse_qsl

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.engine import Session
from app.db.models import User
from app.db.repository import create_user, user_by_telegram_id

_MAX_AGE = 24 * 60 * 60
_WINDOW = 15 * 60
_LIMIT = 5
# shortcut: in-memory per process, lost on restart; move to Redis when api runs more than one worker
_fails: dict[int, list[float]] = {}


def reset_rate_limit() -> None:
    _fails.clear()


def telegram_user(raw: str, bot_token: str, *, now: float | None = None) -> dict:
    if not raw or not bot_token:
        raise ValueError("missing")
    try:
        pairs = dict(parse_qsl(raw, keep_blank_values=True, strict_parsing=True))
    except ValueError as exc:
        raise ValueError("parse") from exc
    received = pairs.pop("hash", None)
    if not received:
        raise ValueError("hash")
    check = "\n".join(f"{key}={value}" for key, value in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if len(calc) != len(received) or not hmac.compare_digest(calc, received):
        raise ValueError("sig")
    try:
        auth_date = int(pairs["auth_date"])
        user = json.loads(pairs["user"])
        user["id"] = int(user["id"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("user") from exc
    age = (time.time() if now is None else now) - auth_date
    if age > _MAX_AGE or age < -60:
        raise ValueError("stale")
    return user


def _too_many(telegram_id: int) -> bool:
    now = time.monotonic()
    recent = [stamp for stamp in _fails.get(telegram_id, ()) if now - stamp < _WINDOW]
    _fails[telegram_id] = recent
    return len(recent) >= _LIMIT


def _note_failure(telegram_id: int) -> None:
    _fails.setdefault(telegram_id, []).append(time.monotonic())


def _clear_failures(telegram_id: int) -> None:
    _fails.pop(telegram_id, None)


async def get_session():
    async with Session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_telegram_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> User:
    raw = request.headers.get("x-telegram-init-data")
    # Header present → always check the signature, even in DEBUG.
    if not raw and settings.debug and settings.debug_dev_telegram_id:
        tg_id = settings.debug_dev_telegram_id
        username = None
        first_name = "dev"
    else:
        try:
            parsed = telegram_user(raw or "", settings.bot_token)
        except ValueError:
            raise HTTPException(status_code=401, detail="unauthorized") from None
        tg_id = parsed["id"]
        username = parsed.get("username")
        first_name = parsed.get("first_name")
    user = await user_by_telegram_id(session, tg_id)
    if user is None:
        user = await create_user(
            session,
            telegram_id=tg_id,
            username=username,
            first_name=first_name,
        )
    return user


async def get_authorized_user(user: User = Depends(get_telegram_user)) -> User:
    if not user.is_authorized:
        raise HTTPException(status_code=403, detail="password_required")
    return user


def password_matches(given: str) -> bool:
    return secrets.compare_digest(given.encode(), settings.app_access_password.encode())


def unlock_allowed(telegram_id: int, password: str) -> None:
    if len(settings.app_access_password.strip()) < 4:
        raise HTTPException(status_code=503, detail="password_not_configured")
    if _too_many(telegram_id):
        raise HTTPException(status_code=429, detail="rate_limited")
    if not password_matches(password):
        _note_failure(telegram_id)
        raise HTTPException(status_code=401, detail="invalid_password")
    _clear_failures(telegram_id)
