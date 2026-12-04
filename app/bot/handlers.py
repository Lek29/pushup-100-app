from dataclasses import asdict, replace
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from app.api.routes import dump_state, load_profile, load_state
from app.config import settings
from app.db.engine import Session
from app.db.repository import create_user, profile_by_user_id, save_profile, user_by_telegram_id
from app.domain.engine import morning_due

router = Router()

ZONES = (
    ("Asia/Irkutsk", "Иркутск"),
    ("Asia/Novosibirsk", "Новосибирск"),
    ("Asia/Yekaterinburg", "Екатеринбург"),
    ("Europe/Moscow", "Москва"),
)


def notifications_keyboard(user) -> InlineKeyboardMarkup:
    flag = "off" if user.notifications_enabled else "on"
    label = "Выключить пуши" if user.notifications_enabled else "Включить пуши"
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=label, callback_data=f"notify:{flag}")]
    ]
    buttons = [
        InlineKeyboardButton(
            text=("✓ " if user.timezone == key else "") + title,
            callback_data=f"tz:{key}",
        )
        for key, title in ZONES
    ]
    rows.append(buttons[:2])
    rows.append(buttons[2:])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def webapp_button(label: str) -> InlineKeyboardMarkup | None:
    url = settings.mini_app_url
    if not url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label, web_app=WebAppInfo(url=url))]]
    )


def start_payload() -> tuple[str, InlineKeyboardMarkup | None]:
    text = "Pushup 100. Тренировка открывается в приложении."
    markup = webapp_button("Открыть тренировку")
    if markup is None:
        text = f"{text}\n{settings.mini_app_url}"
    return text, markup


def _notifications_text(user) -> str:
    flag = "вкл" if user.notifications_enabled else "выкл"
    return f"Пуши: {flag}\nПояс: {user.timezone}"


async def _ensure_user(session, tg):
    user = await user_by_telegram_id(session, tg.id)
    if user is None:
        user = await create_user(
            session,
            telegram_id=tg.id,
            username=tg.username,
            first_name=tg.first_name,
        )
    return user


async def _apply_timezone(session, user, name: str) -> bool:
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return False
    user.timezone = name
    row = await profile_by_user_id(session, user.id)
    if row is not None:
        profile = replace(load_profile(row.profile_data), timezone=name)
        state = load_state(row.state_data)
        if state.morning_checkin_due_at is not None:
            state.morning_checkin_due_at = morning_due(datetime.now(UTC), name)
        await save_profile(
            session,
            user.id,
            profile_data=asdict(profile),
            state_data=dump_state(state),
            next_workout_at=state.next_workout_at,
            morning_checkin_due_at=state.morning_checkin_due_at,
        )
    return True


@router.message(CommandStart())
async def start(message: Message) -> None:
    if message.from_user is None:
        return
    async with Session() as session:
        await _ensure_user(session, message.from_user)
        await session.commit()
    text, markup = start_payload()
    await message.answer(text, reply_markup=markup)


@router.message(Command("notifications"))
async def notifications(message: Message) -> None:
    if message.from_user is None:
        return
    async with Session() as session:
        user = await _ensure_user(session, message.from_user)
        text = _notifications_text(user)
        markup = notifications_keyboard(user)
        await session.commit()
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("notify:"))
async def toggle_pushes(query: CallbackQuery) -> None:
    if query.from_user is None or query.message is None:
        return
    enable = query.data == "notify:on"
    async with Session() as session:
        user = await _ensure_user(session, query.from_user)
        user.notifications_enabled = enable
        text = _notifications_text(user)
        markup = notifications_keyboard(user)
        await session.commit()
    await query.answer()
    await query.message.edit_text(text, reply_markup=markup)


@router.callback_query(F.data.startswith("tz:"))
async def pick_timezone(query: CallbackQuery) -> None:
    if query.from_user is None or query.data is None or query.message is None:
        return
    name = query.data.split(":", 1)[1]
    async with Session() as session:
        user = await _ensure_user(session, query.from_user)
        if not await _apply_timezone(session, user, name):
            await query.answer("Неизвестный пояс")
            return
        text = _notifications_text(user)
        markup = notifications_keyboard(user)
        await session.commit()
    await query.answer("Часовой пояс обновлён")
    await query.message.edit_text(text, reply_markup=markup)
