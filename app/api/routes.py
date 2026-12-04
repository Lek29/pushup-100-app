from dataclasses import asdict, replace
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_authorized_user, get_session, get_telegram_user, unlock_allowed
from app.db.models import AthleteProfile, MorningCheckin, User, WorkoutSession
from app.db.repository import (
    checkins_for_user,
    create_morning_checkin,
    create_workout_session,
    latest_workout_session,
    profile_by_user_id,
    save_profile,
    sessions_for_user,
)
from app.domain.engine import (
    EFFORTS,
    AthleteState,
    InjuryFlags,
    SessionResult,
    Workout,
    active_zones,
    apply_morning_checkin,
    build_workout,
    complete_session,
    extra_zones,
    morning_due,
)
from app.domain.engine import AthleteProfile as DomainProfile
from app.domain.exercises import EXERCISES
from app.domain.onboarding import OnboardingAnswers, calibrate

router = APIRouter()


class UnlockIn(BaseModel):
    password: str


class OnboardingIn(BaseModel):
    baseline_1set_max: int
    goal_1set_max: int
    sessions_per_week: int
    equipment: list[str] = []
    joints: list[str] = []
    pain_score: int = 0
    side: str = "right"
    fatigued: bool = False
    weeks_without_deload: int = 0
    concurrent_pullups: bool = False
    concurrent_abs: bool = False
    timezone: str | None = None


class CompleteIn(BaseModel):
    effort: str = "comfortable"
    actual_sets: list[int] | None = None
    pain_by_zone: dict[str, int] = {}
    pain_increased: bool = False
    pullups: bool = False
    abs: bool = False
    pullups_yesterday: bool = False
    abs_yesterday: bool = False


class MorningIn(BaseModel):
    pain_score: int = Field(ge=0, le=10)
    stiffness_worse: bool = False
    affected_joints: list[str] = []


class SettingsIn(BaseModel):
    notifications_enabled: bool | None = None
    timezone: str | None = None


def _as_dt(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def dump_state(state: AthleteState) -> dict:
    data = asdict(state)
    for key in ("next_workout_at", "morning_checkin_due_at"):
        if isinstance(data[key], datetime):
            data[key] = data[key].isoformat()
    return data


def load_profile(data: dict) -> DomainProfile:
    return DomainProfile(
        baseline_1set_max=int(data["baseline_1set_max"]),
        goal_1set_max=int(data["goal_1set_max"]),
        sessions_per_week=int(data["sessions_per_week"]),
        equipment=tuple(data.get("equipment") or ()),
        joints=tuple(data.get("joints") or ()),
        pain_score=int(data["pain_score"]),
        side=data["side"],
        fatigued=bool(data["fatigued"]),
        weeks_without_deload=int(data["weeks_without_deload"]),
        concurrent_pullups=bool(data["concurrent_pullups"]),
        concurrent_abs=bool(data["concurrent_abs"]),
        timezone=data["timezone"],
    )


def load_state(data: dict) -> AthleteState:
    raw = data["injury"]
    checked = data.get("morning_checked_session_id")
    return AthleteState(
        mode=data["mode"],
        deload_sessions_remaining=int(data["deload_sessions_remaining"]),
        microcycle_day=data["microcycle_day"],
        cycle_number=int(data["cycle_number"]),
        weeks_without_deload=int(data["weeks_without_deload"]),
        day_a_target_volume=int(data["day_a_target_volume"]),
        day_a_sets_count=int(data["day_a_sets_count"]),
        day_a_rest_sec=int(data["day_a_rest_sec"]),
        day_b_variant=data["day_b_variant"],
        day_c_long_set_pct=float(data["day_c_long_set_pct"]),
        clean_pain_zero_sessions=int(data["clean_pain_zero_sessions"]),
        min_target_rir=int(data["min_target_rir"]),
        injury=InjuryFlags(
            wrist=bool(raw.get("wrist", False)),
            elbow=bool(raw.get("elbow", False)),
            shoulder=bool(raw.get("shoulder", False)),
            lower_back=bool(raw.get("lower_back", False)),
            left_arm=bool(raw.get("left_arm", False)),
            side=raw.get("side") or "right",
            severity_zone=raw.get("severity_zone") or "GREEN",
        ),
        last_rest_hours=int(data.get("last_rest_hours", 48)),
        next_workout_at=_as_dt(data.get("next_workout_at")),
        morning_checkin_due_at=_as_dt(data.get("morning_checkin_due_at")),
        last_session_id=int(data.get("last_session_id") or 0),
        last_session_pain=int(data.get("last_session_pain") or 0),
        morning_checked_session_id=None if checked is None else int(checked),
    )


def _load(row: AthleteProfile) -> tuple[DomainProfile, AthleteState]:
    return load_profile(row.profile_data), load_state(row.state_data)


async def _require_profile(session: AsyncSession, user: User) -> AthleteProfile:
    row = await profile_by_user_id(session, user.id)
    if row is None:
        raise HTTPException(status_code=404, detail="profile_required")
    return row


async def _save(
    session: AsyncSession,
    user_id: int,
    profile: DomainProfile,
    state: AthleteState,
) -> None:
    await save_profile(
        session,
        user_id,
        profile_data=asdict(profile),
        state_data=dump_state(state),
        next_workout_at=state.next_workout_at,
        morning_checkin_due_at=state.morning_checkin_due_at,
    )


async def me_view(session: AsyncSession, user: User) -> dict:
    profile = await profile_by_user_id(session, user.id)
    return {
        "is_authorized": user.is_authorized,
        "has_profile": profile is not None,
        "notifications_enabled": user.notifications_enabled,
        "timezone": user.timezone,
    }


def _session_history(row: WorkoutSession) -> dict:
    decisions = row.engine_decisions or {}
    return {
        "id": row.id,
        "completed_at": row.completed_at,
        "mode": row.mode,
        "microcycle_day": row.microcycle_day,
        "planned_sets": row.planned_sets,
        "actual_sets": row.actual_sets,
        "difficulty_level": row.difficulty_level,
        "pain_score": row.pain_score,
        "pain_increased": row.pain_increased,
        "headline": decisions.get("headline"),
        "next_workout_label": decisions.get("next_workout_label"),
    }


def _checkin_out(row: MorningCheckin) -> dict:
    return {
        "id": row.id,
        "session_id": row.session_id,
        "created_at": row.created_at,
        "pain_score": row.pain_score,
        "stiffness_worse": row.stiffness_worse,
        "affected_joints": row.affected_joints,
    }


def _guides() -> dict:
    return {
        key: {
            "short": item.short,
            "purpose": item.purpose,
            "startPos": item.start_pos,
            "tech": list(item.phases),
            "focus": item.sensations,
            "mistakes": item.mistakes,
            "control": item.control,
            "alt": item.alternatives,
        }
        for key, item in EXERCISES.items()
    }


def _workout_body(state: AthleteState, workout: Workout) -> dict:
    return {
        "mode": state.mode,
        "microcycle_day": state.microcycle_day,
        "medical_pause": state.mode == "MEDICAL_PAUSE",
        "next_workout_at": state.next_workout_at,
        "morning_checkin_due_at": state.morning_checkin_due_at,
        "morning_checkin_pending": state.morning_checkin_due_at is not None,
        "est_minutes": workout.est_minutes,
        "zones": [{"key": zone.key, "label": zone.label} for zone in active_zones(state)],
        "extra_zones": [{"key": zone.key, "label": zone.label} for zone in extra_zones(state)],
        "guides": _guides(),
        "workout": asdict(workout),
    }


@router.get("/api/me")
async def me(
    user: User = Depends(get_telegram_user),
    session: AsyncSession = Depends(get_session),
):
    return await me_view(session, user)


@router.post("/api/auth/unlock")
async def unlock(
    body: UnlockIn,
    user: User = Depends(get_telegram_user),
    session: AsyncSession = Depends(get_session),
):
    unlock_allowed(user.telegram_id, body.password)
    user.is_authorized = True
    return await me_view(session, user)


@router.post("/api/onboarding")
async def onboarding(
    body: OnboardingIn,
    user: User = Depends(get_authorized_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        profile, state = calibrate(
            OnboardingAnswers(
                baseline_1set_max=body.baseline_1set_max,
                goal_1set_max=body.goal_1set_max,
                sessions_per_week=body.sessions_per_week,
                equipment=tuple(body.equipment),
                joints=tuple(body.joints),
                pain_score=body.pain_score,
                side=body.side,
                fatigued=body.fatigued,
                weeks_without_deload=body.weeks_without_deload,
                concurrent_pullups=body.concurrent_pullups,
                concurrent_abs=body.concurrent_abs,
                timezone=body.timezone or user.timezone,
            ),
            now=datetime.now(UTC),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    user.timezone = profile.timezone
    await _save(session, user.id, profile, state)
    return _workout_body(state, build_workout(profile, state))


@router.get("/api/workout/current")
async def current_workout(
    user: User = Depends(get_authorized_user),
    session: AsyncSession = Depends(get_session),
):
    profile, state = _load(await _require_profile(session, user))
    return _workout_body(state, build_workout(profile, state))


@router.post("/api/workout/complete")
async def complete_workout(
    body: CompleteIn,
    user: User = Depends(get_authorized_user),
    session: AsyncSession = Depends(get_session),
):
    if body.effort not in EFFORTS:
        raise HTTPException(status_code=422, detail="unknown_effort")
    for score in body.pain_by_zone.values():
        if score < 0 or score > 10:
            raise HTTPException(status_code=422, detail="pain_score")
    row = await _require_profile(session, user)
    profile, state = _load(row)
    if state.mode == "MEDICAL_PAUSE":
        raise HTTPException(status_code=409, detail="medical_pause")
    done_mode = state.mode
    done_day = state.microcycle_day
    workout = build_workout(profile, state)
    main = next((step for step in workout.steps if step.is_main), None)
    planned = list(main.sets) if main else []
    actual = planned if body.actual_sets is None else list(body.actual_sets)
    now = datetime.now(UTC)
    outcome = complete_session(
        profile,
        state,
        workout,
        SessionResult(
            effort=body.effort,
            actual_sets=tuple(actual),
            pain_by_zone=dict(body.pain_by_zone),
            pain_increased=body.pain_increased,
            pullups=body.pullups,
            abs=body.abs,
            pullups_yesterday=body.pullups_yesterday,
            abs_yesterday=body.abs_yesterday,
        ),
        now,
    )
    await create_workout_session(
        session,
        user_id=user.id,
        completed_at=now,
        mode=done_mode,
        microcycle_day=done_day,
        planned_sets=planned,
        actual_sets=actual,
        difficulty_level=body.effort,
        pain_score=outcome.max_pain,
        pain_increased=body.pain_increased,
        pain_joints=dict(body.pain_by_zone),
        concurrent_flags={
            "pullups": body.pullups,
            "abs": body.abs,
            "pullups_yesterday": body.pullups_yesterday,
            "abs_yesterday": body.abs_yesterday,
        },
        engine_decisions=asdict(outcome),
    )
    await _save(session, user.id, profile, state)
    return {
        "headline": outcome.headline,
        "message": outcome.message,
        "next_workout_label": outcome.next_workout_label,
        "actual_total": outcome.actual_total,
        "rest_hours": outcome.rest_hours,
        "rules": list(outcome.rules),
        "mode": state.mode,
        "microcycle_day": state.microcycle_day,
        "next_workout_at": state.next_workout_at,
        "morning_checkin_due_at": state.morning_checkin_due_at,
    }


@router.post("/api/checkin/morning")
async def morning_checkin(
    body: MorningIn,
    user: User = Depends(get_authorized_user),
    session: AsyncSession = Depends(get_session),
):
    profile, state = _load(await _require_profile(session, user))
    outcome = apply_morning_checkin(
        profile,
        state,
        body.pain_score,
        body.stiffness_worse,
        datetime.now(UTC),
    )
    latest = await latest_workout_session(session, user.id)
    await create_morning_checkin(
        session,
        user_id=user.id,
        session_id=latest.id if latest else None,
        pain_score=body.pain_score,
        stiffness_worse=body.stiffness_worse,
        affected_joints=list(body.affected_joints),
    )
    await _save(session, user.id, profile, state)
    return {
        "rules": list(outcome.rules),
        "cleared_pause": outcome.cleared_pause,
        "mode": state.mode,
        "next_workout_at": state.next_workout_at,
        "morning_checkin_due_at": state.morning_checkin_due_at,
    }


@router.patch("/api/me/settings")
async def update_settings(
    body: SettingsIn,
    user: User = Depends(get_authorized_user),
    session: AsyncSession = Depends(get_session),
):
    if body.notifications_enabled is not None:
        user.notifications_enabled = body.notifications_enabled
    if body.timezone is not None:
        try:
            ZoneInfo(body.timezone)
        except ZoneInfoNotFoundError:
            raise HTTPException(status_code=422, detail="unknown_timezone") from None
        user.timezone = body.timezone
        row = await profile_by_user_id(session, user.id)
        if row is not None:
            profile, state = _load(row)
            profile = replace(profile, timezone=body.timezone)
            if state.morning_checkin_due_at is not None:
                state.morning_checkin_due_at = morning_due(datetime.now(UTC), body.timezone)
            await _save(session, user.id, profile, state)
    return await me_view(session, user)


@router.get("/api/history")
async def history(
    user: User = Depends(get_authorized_user),
    session: AsyncSession = Depends(get_session),
):
    rows = await sessions_for_user(session, user.id)
    return {"sessions": [_session_history(row) for row in rows]}


@router.get("/api/profile/export")
async def export_profile(
    user: User = Depends(get_authorized_user),
    session: AsyncSession = Depends(get_session),
):
    row = await profile_by_user_id(session, user.id)
    sessions = await sessions_for_user(session, user.id)
    checkins = await checkins_for_user(session, user.id)
    return {
        "telegram_id": user.telegram_id,
        "username": user.username,
        "first_name": user.first_name,
        "timezone": user.timezone,
        "notifications_enabled": user.notifications_enabled,
        "is_authorized": user.is_authorized,
        "profile": None if row is None else row.profile_data,
        "state": None if row is None else row.state_data,
        "next_workout_at": None if row is None else row.next_workout_at,
        "morning_checkin_due_at": None if row is None else row.morning_checkin_due_at,
        "sessions": [
            {
                "id": item.id,
                "completed_at": item.completed_at,
                "mode": item.mode,
                "microcycle_day": item.microcycle_day,
                "planned_sets": item.planned_sets,
                "actual_sets": item.actual_sets,
                "difficulty_level": item.difficulty_level,
                "pain_score": item.pain_score,
                "pain_increased": item.pain_increased,
                "pain_joints": item.pain_joints,
                "concurrent_flags": item.concurrent_flags,
                "engine_decisions": item.engine_decisions,
            }
            for item in sessions
        ],
        "checkins": [_checkin_out(item) for item in checkins],
    }
