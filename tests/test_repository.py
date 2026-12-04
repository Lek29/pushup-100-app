from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.engine import Session, engine
from app.db.repository import (
    create_morning_checkin,
    create_user,
    create_workout_session,
    save_profile,
    user_by_telegram_id,
)

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)


@pytest.fixture
async def db():
    try:
        async with Session() as session:
            await session.begin()
            try:
                yield session
            finally:
                await session.rollback()
    finally:
        # The pool is process-global; the next test gets a new event loop.
        await engine.dispose()


async def test_repository_roundtrip(db):
    user = await create_user(db, telegram_id=9001, username="lifter", first_name="Ann")
    assert user.is_authorized is False
    assert user.notifications_enabled is True
    assert user.timezone == "Asia/Irkutsk"
    assert user.created_at is not None
    assert (await user_by_telegram_id(db, 9001)).id == user.id
    assert await user_by_telegram_id(db, 9002) is None

    profile = await save_profile(
        db,
        user.id,
        profile_data={"baseline_1set_max": 50},
        state_data={"mode": "DELOAD", "microcycle_day": "A"},
        next_workout_at=NOW + timedelta(hours=72),
        morning_checkin_due_at=NOW + timedelta(hours=17),
    )
    assert profile.updated_at is not None
    updated = await save_profile(
        db,
        user.id,
        profile_data={"baseline_1set_max": 55},
        state_data={"mode": "NORMAL", "microcycle_day": "B"},
        next_workout_at=None,
        morning_checkin_due_at=None,
    )
    assert updated.user_id == user.id
    assert updated.profile_data["baseline_1set_max"] == 55
    assert updated.state_data["mode"] == "NORMAL"
    assert updated.next_workout_at is None
    assert updated.morning_checkin_due_at is None

    workout = await create_workout_session(
        db,
        user_id=user.id,
        completed_at=NOW,
        mode="DELOAD",
        microcycle_day="A",
        planned_sets=[15, 15, 15, 15],
        actual_sets=[15, 14, 15, 15],
        difficulty_level="comfortable",
        pain_score=2,
        pain_increased=False,
        pain_joints={"elbow": 2},
        concurrent_flags={"pullups": False, "abs": True},
        engine_decisions={"rules": ["RULE_0B_YELLOW_JOINT"]},
    )
    checkin = await create_morning_checkin(
        db,
        user_id=user.id,
        session_id=workout.id,
        pain_score=1,
        stiffness_worse=True,
        affected_joints=["elbow"],
    )
    assert checkin.created_at is not None
    assert checkin.session_id == workout.id
    assert checkin.stiffness_worse is True

    await db.refresh(user)
    await db.refresh(updated)
    await db.refresh(workout)
    await db.refresh(checkin)
    assert user.username == "lifter"
    assert updated.profile_data == {"baseline_1set_max": 55}
    assert workout.actual_sets == [15, 14, 15, 15]
    assert checkin.affected_joints == ["elbow"]


async def test_telegram_id_is_unique(db):
    await create_user(db, telegram_id=9001)
    with pytest.raises(IntegrityError):
        await create_user(db, telegram_id=9001)
