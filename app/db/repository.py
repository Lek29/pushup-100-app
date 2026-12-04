from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AthleteProfile, MorningCheckin, User, WorkoutSession


async def create_user(
    session: AsyncSession,
    *,
    telegram_id: int,
    username: str | None = None,
    first_name: str | None = None,
    timezone: str = "Asia/Irkutsk",
) -> User:
    user = User(
        telegram_id=telegram_id,
        username=username,
        first_name=first_name,
        timezone=timezone,
    )
    session.add(user)
    await session.flush()
    return user


async def user_by_telegram_id(session: AsyncSession, telegram_id: int) -> User | None:
    return await session.scalar(select(User).where(User.telegram_id == telegram_id))


async def profile_by_user_id(session: AsyncSession, user_id: int) -> AthleteProfile | None:
    return await session.get(AthleteProfile, user_id)


async def sessions_for_user(session: AsyncSession, user_id: int) -> list[WorkoutSession]:
    rows = await session.scalars(
        select(WorkoutSession)
        .where(WorkoutSession.user_id == user_id)
        .order_by(WorkoutSession.id.desc())
    )
    return list(rows)


async def latest_workout_session(session: AsyncSession, user_id: int) -> WorkoutSession | None:
    return await session.scalar(
        select(WorkoutSession)
        .where(WorkoutSession.user_id == user_id)
        .order_by(WorkoutSession.id.desc())
        .limit(1)
    )


async def checkins_for_user(session: AsyncSession, user_id: int) -> list[MorningCheckin]:
    rows = await session.scalars(
        select(MorningCheckin)
        .where(MorningCheckin.user_id == user_id)
        .order_by(MorningCheckin.id.desc())
    )
    return list(rows)


async def save_profile(
    session: AsyncSession,
    user_id: int,
    *,
    profile_data: dict,
    state_data: dict,
    next_workout_at: datetime | None,
    morning_checkin_due_at: datetime | None,
) -> AthleteProfile:
    # Notification cursors stay put: this writes the training snapshot only.
    profile = await session.get(AthleteProfile, user_id)
    if profile is None:
        profile = AthleteProfile(
            user_id=user_id,
            profile_data=profile_data,
            state_data=state_data,
            next_workout_at=next_workout_at,
            morning_checkin_due_at=morning_checkin_due_at,
        )
        session.add(profile)
    else:
        profile.profile_data = profile_data
        profile.state_data = state_data
        profile.next_workout_at = next_workout_at
        profile.morning_checkin_due_at = morning_checkin_due_at
    await session.flush()
    return profile


async def create_workout_session(
    session: AsyncSession,
    *,
    user_id: int,
    completed_at: datetime,
    mode: str,
    microcycle_day: str,
    planned_sets: list,
    actual_sets: list,
    difficulty_level: str,
    pain_score: int,
    pain_increased: bool,
    pain_joints: dict,
    concurrent_flags: dict,
    engine_decisions: dict,
) -> WorkoutSession:
    row = WorkoutSession(
        user_id=user_id,
        completed_at=completed_at,
        mode=mode,
        microcycle_day=microcycle_day,
        planned_sets=planned_sets,
        actual_sets=actual_sets,
        difficulty_level=difficulty_level,
        pain_score=pain_score,
        pain_increased=pain_increased,
        pain_joints=pain_joints,
        concurrent_flags=concurrent_flags,
        engine_decisions=engine_decisions,
    )
    session.add(row)
    await session.flush()
    return row


async def create_morning_checkin(
    session: AsyncSession,
    *,
    user_id: int,
    pain_score: int,
    stiffness_worse: bool,
    affected_joints: list,
    session_id: int | None = None,
) -> MorningCheckin:
    row = MorningCheckin(
        user_id=user_id,
        session_id=session_id,
        pain_score=pain_score,
        stiffness_worse=stiffness_worse,
        affected_joints=affected_joints,
    )
    session.add(row)
    await session.flush()
    return row
