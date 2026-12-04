from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import SendMessage
from sqlalchemy import delete, select

from app.api.routes import dump_state
from app.bot.handlers import start_payload
from app.bot.scheduler import MORNING_TEXT, dispatch_pushes
from app.config import settings
from app.db.engine import Session, engine
from app.db.models import AthleteProfile, User
from app.db.repository import create_user, profile_by_user_id, save_profile
from app.domain.onboarding import OnboardingAnswers, calibrate

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
HTTP = "http://localhost:8000"
HTTPS = "https://pushup.example"


class FakeBot:
    def __init__(self, forbidden: set[int] | None = None, fail: set[int] | None = None):
        self.sent: list[tuple] = []
        self.forbidden = forbidden or set()
        self.fail = fail or set()

    async def send_message(self, chat_id, text, reply_markup=None):
        if chat_id in self.forbidden:
            raise TelegramForbiddenError(
                method=SendMessage(chat_id=chat_id, text=text),
                message="bot was blocked by the user",
            )
        if chat_id in self.fail:
            raise TelegramBadRequest(
                method=SendMessage(chat_id=chat_id, text=text),
                message="Bad Request: button url is invalid",
            )
        self.sent.append((chat_id, text, reply_markup))


@pytest.fixture
async def db():
    try:
        async with Session() as session:
            yield session
    finally:
        async with Session() as session:
            ids = list(
                await session.scalars(select(User.id).where(User.telegram_id >= 91000))
            )
            if ids:
                await session.execute(
                    delete(AthleteProfile).where(AthleteProfile.user_id.in_(ids))
                )
                await session.execute(delete(User).where(User.id.in_(ids)))
                await session.commit()
        await engine.dispose()


async def _athlete(
    db,
    telegram_id: int,
    *,
    authorized: bool = True,
    notifications: bool = True,
    next_at: datetime | None = NOW,
    morning_at: datetime | None = None,
    last_notified: datetime | None = None,
    morning_notified: datetime | None = None,
):
    user = await create_user(db, telegram_id=telegram_id)
    user.is_authorized = authorized
    user.notifications_enabled = notifications
    profile, state = calibrate(OnboardingAnswers(20, 50, 3), now=NOW)
    state.next_workout_at = next_at
    state.morning_checkin_due_at = morning_at
    row = await save_profile(
        db,
        user.id,
        profile_data=asdict(profile),
        state_data=dump_state(state),
        next_workout_at=next_at,
        morning_checkin_due_at=morning_at,
    )
    row.last_notified_workout_at = last_notified
    row.morning_checkin_notified_at = morning_notified
    await db.flush()
    return user


def test_start_http_is_text(monkeypatch):
    monkeypatch.setattr(settings, "mini_app_url", HTTP)
    text, markup = start_payload()
    assert markup is None
    assert text.endswith(HTTP)


def test_start_https_is_button(monkeypatch):
    monkeypatch.setattr(settings, "mini_app_url", HTTPS)
    text, markup = start_payload()
    assert HTTPS not in text
    button = markup.inline_keyboard[0][0]
    assert button.text == "Открыть тренировку"
    assert button.web_app.url == HTTPS


async def test_workout_push_once_and_skips(db, monkeypatch):
    monkeypatch.setattr(settings, "mini_app_url", HTTP)
    due = await _athlete(db, 91001)
    await _athlete(db, 91002, authorized=False)
    await _athlete(db, 91003, notifications=False)
    await _athlete(db, 91004, next_at=NOW + timedelta(days=1))
    await _athlete(db, 91005, last_notified=NOW)
    again = await _athlete(db, 91006, last_notified=NOW - timedelta(hours=1))
    bot = FakeBot()

    await dispatch_pushes(bot, db, now=NOW)
    assert {item[0] for item in bot.sent} == {91001, 91006}
    assert all("День A" in item[1] and item[1].endswith(HTTP) for item in bot.sent)
    assert all(item[2] is None for item in bot.sent)

    await dispatch_pushes(bot, db, now=NOW)
    assert len(bot.sent) == 2
    assert (await profile_by_user_id(db, due.id)).last_notified_workout_at == NOW
    assert (await profile_by_user_id(db, again.id)).last_notified_workout_at == NOW


async def test_https_launch_button(db, monkeypatch):
    monkeypatch.setattr(settings, "mini_app_url", HTTPS)
    await _athlete(db, 91011)
    bot = FakeBot()

    await dispatch_pushes(bot, db, now=NOW)

    button = bot.sent[0][2].inline_keyboard[0][0]
    assert button.text == "Начать"
    assert button.web_app.url == HTTPS
    assert HTTPS not in bot.sent[0][1]


async def test_morning_push_once(db, monkeypatch):
    monkeypatch.setattr(settings, "mini_app_url", HTTPS)
    later = NOW + timedelta(days=2)
    await _athlete(db, 91021, next_at=later, morning_at=NOW)
    await _athlete(db, 91022, next_at=later, morning_at=NOW, morning_notified=NOW)
    await _athlete(db, 91023, authorized=False, next_at=later, morning_at=NOW)
    bot = FakeBot()

    await dispatch_pushes(bot, db, now=NOW)
    assert len(bot.sent) == 1
    assert bot.sent[0][0] == 91021
    assert bot.sent[0][1] == MORNING_TEXT
    assert bot.sent[0][2].inline_keyboard[0][0].text == "Начать"
    assert bot.sent[0][2].inline_keyboard[0][0].web_app.url == HTTPS

    await dispatch_pushes(bot, db, now=NOW)
    assert len(bot.sent) == 1


async def test_forbidden_disables_and_continues(db, monkeypatch):
    monkeypatch.setattr(settings, "mini_app_url", HTTP)
    blocked = await _athlete(db, 91031)
    ok = await _athlete(db, 91032)
    bot = FakeBot(forbidden={91031})

    await dispatch_pushes(bot, db, now=NOW)

    assert [item[0] for item in bot.sent] == [91032]
    async with Session() as other:
        blocked_user = await other.scalar(select(User).where(User.telegram_id == 91031))
        ok_profile = await profile_by_user_id(other, ok.id)
        blocked_profile = await profile_by_user_id(other, blocked.id)
    assert blocked_user.notifications_enabled is False
    assert blocked_profile.last_notified_workout_at is None
    assert ok_profile.last_notified_workout_at == NOW


async def test_api_error_skips_without_stopping(db, monkeypatch):
    monkeypatch.setattr(settings, "mini_app_url", HTTP)
    failed = await _athlete(db, 91041)
    ok = await _athlete(db, 91042)
    bot = FakeBot(fail={91041})

    await dispatch_pushes(bot, db, now=NOW)

    assert [item[0] for item in bot.sent] == [91042]
    async with Session() as other:
        failed_user = await other.scalar(select(User).where(User.telegram_id == 91041))
        failed_profile = await profile_by_user_id(other, failed.id)
        ok_profile = await profile_by_user_id(other, ok.id)
    assert failed_user.notifications_enabled is True
    assert failed_profile.last_notified_workout_at is None
    assert ok_profile.last_notified_workout_at == NOW

    bot.fail.clear()
    await dispatch_pushes(bot, db, now=NOW)
    assert [item[0] for item in bot.sent] == [91042, 91041]
