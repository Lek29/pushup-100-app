import logging
from datetime import UTC, datetime

from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes import load_profile, load_state
from app.config import settings
from app.db.engine import Session
from app.db.models import AthleteProfile
from app.db.repository import due_mornings, due_workouts
from app.domain.engine import build_workout

log = logging.getLogger(__name__)

MORNING_TEXT = "Утренний чек-ин: как суставы после сна?"
LAUNCH = "Начать"


def webapp_button(label: str) -> InlineKeyboardMarkup | None:
    url = settings.mini_app_url
    if not url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label, web_app=WebAppInfo(url=url))]]
    )


def push_content(text: str) -> tuple[str, InlineKeyboardMarkup | None]:
    markup = webapp_button(LAUNCH)
    if markup is None:
        text = f"{text}\n{settings.mini_app_url}"
    return text, markup


def session_title(row: AthleteProfile) -> str:
    workout = build_workout(load_profile(row.profile_data), load_state(row.state_data))
    return workout.subtitle


def _mark_workout(profile: AthleteProfile) -> None:
    profile.last_notified_workout_at = profile.next_workout_at


def _mark_morning(profile: AthleteProfile) -> None:
    profile.morning_checkin_notified_at = profile.morning_checkin_due_at


async def _one(bot, session: AsyncSession, user, profile: AthleteProfile, text: str, mark) -> None:
    body, markup = push_content(text)
    try:
        await bot.send_message(user.telegram_id, body, reply_markup=markup)
    except TelegramForbiddenError:
        user.notifications_enabled = False
    except TelegramAPIError:
        log.exception("push skipped telegram_id=%s", user.telegram_id)
    else:
        mark(profile)
    await session.commit()


async def dispatch_pushes(bot, session: AsyncSession, *, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    for user, profile in await due_workouts(session, now):
        await _one(bot, session, user, profile, session_title(profile), _mark_workout)
    for user, profile in await due_mornings(session, now):
        await _one(bot, session, user, profile, MORNING_TEXT, _mark_morning)


async def run_once(bot) -> None:
    async with Session() as session:
        await dispatch_pushes(bot, session)
