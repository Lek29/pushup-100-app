from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, String, false, func, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(255))
    first_name: Mapped[str | None] = mapped_column(String(255))
    is_authorized: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    timezone: Mapped[str] = mapped_column(
        String(64), default="Asia/Irkutsk", server_default="Asia/Irkutsk"
    )
    notifications_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AthleteProfile(Base):
    __tablename__ = "athlete_profiles"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    profile_data: Mapped[dict] = mapped_column(JSONB)
    state_data: Mapped[dict] = mapped_column(JSONB)
    next_workout_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_notified_workout_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    morning_checkin_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    morning_checkin_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WorkoutSession(Base):
    __tablename__ = "workout_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    mode: Mapped[str] = mapped_column(String(32))
    microcycle_day: Mapped[str] = mapped_column(String(8))
    planned_sets: Mapped[list] = mapped_column(JSONB)
    actual_sets: Mapped[list] = mapped_column(JSONB)
    difficulty_level: Mapped[str] = mapped_column(String(32))
    pain_score: Mapped[int]
    pain_increased: Mapped[bool]
    pain_joints: Mapped[dict] = mapped_column(JSONB)
    concurrent_flags: Mapped[dict] = mapped_column(JSONB)
    engine_decisions: Mapped[dict] = mapped_column(JSONB)


class MorningCheckin(Base):
    __tablename__ = "morning_checkins"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("workout_sessions.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    pain_score: Mapped[int]
    stiffness_worse: Mapped[bool]
    affected_joints: Mapped[list] = mapped_column(JSONB)
