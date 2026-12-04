from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfoNotFoundError

from app.domain.engine import AthleteProfile, AthleteState, InjuryFlags, morning_due

_JOINTS = ("wrist", "elbow", "shoulder", "lower_back", "left_arm")
_BANDS = {"band", "резинка", "banded"}
_PACKS = {"backpack", "рюкзак"}


@dataclass(frozen=True)
class OnboardingAnswers:
    baseline_1set_max: int
    goal_1set_max: int
    sessions_per_week: int
    equipment: tuple[str, ...] = ()
    joints: tuple[str, ...] = ()
    pain_score: int = 0
    side: str = "right"
    fatigued: bool = False
    weeks_without_deload: int = 0
    concurrent_pullups: bool = False
    concurrent_abs: bool = False
    timezone: str = "Asia/Irkutsk"


def _has(equipment: tuple[str, ...], names: set[str]) -> bool:
    return bool({item.casefold() for item in equipment} & names)


def calibrate(
    answers: OnboardingAnswers,
    now: datetime | None = None,
) -> tuple[AthleteProfile, AthleteState]:
    if answers.baseline_1set_max < 1 or answers.goal_1set_max < 1:
        raise ValueError("baseline and goal must be >= 1")
    if not 1 <= answers.sessions_per_week <= 7:
        raise ValueError("sessions_per_week must be 1..7")
    if not 0 <= answers.pain_score <= 10:
        raise ValueError("pain_score must be 0..10")
    if answers.side not in ("left", "right"):
        raise ValueError("side must be left or right")
    unknown = set(answers.joints) - set(_JOINTS)
    if unknown:
        raise ValueError(f"unknown joints: {sorted(unknown)}")
    if answers.weeks_without_deload < 0:
        raise ValueError("weeks_without_deload must be >= 0")
    clock = now or datetime.now().astimezone()
    try:
        morning_due(clock, answers.timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown timezone: {answers.timezone}") from exc

    pain = answers.pain_score
    tired = answers.fatigued or answers.weeks_without_deload >= 3
    yellow = 1 <= pain <= 3
    red = pain >= 4
    if red:
        mode = "MEDICAL_PAUSE"
    elif yellow or tired:
        mode = "DELOAD"
    else:
        mode = "NORMAL"

    if red:
        zone = "RED"
    elif yellow:
        zone = "YELLOW"
    else:
        zone = "GREEN"

    if yellow or red or _has(answers.equipment, _BANDS):
        day_b = "banded_pushup_15kg"
    elif _has(answers.equipment, _PACKS):
        day_b = "backpack"
    else:
        day_b = "classic"

    profile = AthleteProfile(
        baseline_1set_max=answers.baseline_1set_max,
        goal_1set_max=answers.goal_1set_max,
        sessions_per_week=answers.sessions_per_week,
        equipment=tuple(answers.equipment),
        joints=tuple(answers.joints),
        pain_score=pain,
        side=answers.side,
        fatigued=answers.fatigued,
        weeks_without_deload=answers.weeks_without_deload,
        concurrent_pullups=answers.concurrent_pullups,
        concurrent_abs=answers.concurrent_abs,
        timezone=answers.timezone,
    )
    state = AthleteState(
        mode=mode,
        deload_sessions_remaining=2 if mode == "DELOAD" else 0,
        microcycle_day="A",
        cycle_number=1,
        weeks_without_deload=0 if mode != "NORMAL" else answers.weeks_without_deload,
        day_a_target_volume=114,
        day_a_sets_count=6,
        day_a_rest_sec=120,
        day_b_variant=day_b,
        day_c_long_set_pct=0.70,
        clean_pain_zero_sessions=0,
        min_target_rir=2 if zone in ("YELLOW", "RED") else 1,
        injury=InjuryFlags(
            wrist="wrist" in answers.joints,
            elbow="elbow" in answers.joints,
            shoulder="shoulder" in answers.joints,
            lower_back="lower_back" in answers.joints,
            left_arm="left_arm" in answers.joints,
            side=answers.side,
            severity_zone=zone,
        ),
    )
    if mode == "MEDICAL_PAUSE":
        state.next_workout_at = None
        state.morning_checkin_due_at = morning_due(clock, profile.timezone)
    else:
        state.next_workout_at = clock.astimezone(UTC)
        state.morning_checkin_due_at = (
            morning_due(clock, profile.timezone) if zone == "YELLOW" else None
        )
    return profile, state
