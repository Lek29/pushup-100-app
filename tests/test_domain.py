from datetime import UTC, datetime, timedelta

import pytest

from app.domain.engine import (
    EFFORTS,
    RULE_0A_RED_STOP,
    RULE_0B_YELLOW_JOINT,
    RULE_CONCURRENT_GUARD,
    SessionResult,
    active_zones,
    apply_morning_checkin,
    build_workout,
    complete_session,
)
from app.domain.exercises import EXERCISES
from app.domain.onboarding import OnboardingAnswers, calibrate

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
IRKUTSK_MORNING = datetime(2026, 12, 5, 0, 0, tzinfo=UTC)


def answers(**kwargs) -> OnboardingAnswers:
    base = {
        "baseline_1set_max": 50,
        "goal_1set_max": 100,
        "sessions_per_week": 3,
        "equipment": ("band",),
        "timezone": "Asia/Irkutsk",
    }
    base.update(kwargs)
    return OnboardingAnswers(**base)


def start(**kwargs):
    return calibrate(answers(**kwargs), NOW)


def finish(profile, state, workout, **kwargs):
    planned = next(step.sets for step in workout.steps if step.is_main)
    return complete_session(
        profile,
        state,
        workout,
        SessionResult(
            effort=kwargs.get("effort", "comfortable"),
            actual_sets=kwargs.get("actual", planned),
            pain_by_zone=kwargs.get("pain"),
            pain_increased=kwargs.get("increased", False),
            pullups=kwargs.get("pullups", False),
            abs=kwargs.get("abs", False),
            pullups_yesterday=kwargs.get("pullups_yesterday", False),
            abs_yesterday=kwargs.get("abs_yesterday", False),
        ),
        NOW,
    )


def test_exercises_keep_full_biomechanics():
    assert set(EXERCISES) == {
        "warmup_joint",
        "band_pull_aparts",
        "plank_protraction",
        "warmup_pushup",
        "classic_pushups",
        "banded_pushups",
        "face_pulls",
        "stretch",
    }
    for exercise in EXERCISES.values():
        assert exercise.short
        assert exercise.purpose
        assert exercise.start_pos
        assert exercise.phases
        assert exercise.sensations
        assert exercise.mistakes
        assert exercise.control
        assert exercise.alternatives


def test_effort_map():
    assert (EFFORTS["easy"].rpe, EFFORTS["easy"].rir) == (6.5, 4)
    assert (EFFORTS["comfortable"].rpe, EFFORTS["comfortable"].rir) == (7.5, 3)
    hard = EFFORTS["hard_clean"]
    assert (hard.rpe, hard.rir, hard.tech_fail) == (8.5, 2, False)
    assert EFFORTS["limit"].rpe == 9.5
    assert EFFORTS["limit"].rir == 0
    assert EFFORTS["limit"].tech_fail is True
    assert EFFORTS["easy"].title == "Легко"
    assert EFFORTS["limit"].title == "На пределе"


def test_onboarding_healthy_starts_cycle():
    profile, state = start()
    assert state.mode == "NORMAL"
    assert state.microcycle_day == "A"
    assert state.min_target_rir == 1
    assert state.injury.severity_zone == "GREEN"
    assert state.next_workout_at == NOW
    assert state.morning_checkin_due_at is None
    assert profile.sessions_per_week == 3
    workout = build_workout(profile, state)
    assert workout.type == "DAY_A"
    assert workout.steps[4].sets == (19, 19, 19, 19, 19, 19)


def test_onboarding_pain_fatigue_and_red():
    _, yellow = start(joints=("elbow", "shoulder"), pain_score=2, side="right")
    assert yellow.mode == "DELOAD"
    assert yellow.injury.severity_zone == "YELLOW"
    assert yellow.min_target_rir == 2
    assert yellow.day_c_long_set_pct == 0.70
    assert yellow.day_b_variant == "banded_pushup_15kg"
    assert yellow.deload_sessions_remaining == 2
    assert yellow.morning_checkin_due_at == IRKUTSK_MORNING
    assert [zone.label for zone in active_zones(yellow)] == ["Правое плечо", "Правый локоть"]

    _, tired = start(fatigued=True)
    assert tired.mode == "DELOAD"
    assert tired.injury.severity_zone == "GREEN"

    _, burned = start(weeks_without_deload=3)
    assert burned.mode == "DELOAD"
    assert burned.weeks_without_deload == 0

    _, red = start(pain_score=4, joints=("elbow",))
    assert red.mode == "MEDICAL_PAUSE"
    assert red.injury.severity_zone == "RED"
    assert red.next_workout_at is None
    assert red.morning_checkin_due_at == IRKUTSK_MORNING


def test_onboarding_rejects_bad_input():
    with pytest.raises(ValueError):
        start(baseline_1set_max=0)
    with pytest.raises(ValueError):
        start(joints=("knee",))
    with pytest.raises(ValueError):
        start(timezone="Not/AZone")


def test_deload_workout_and_cycle_transition():
    profile, state = start(fatigued=True)
    first = build_workout(profile, state)
    assert first.subtitle == "Разгрузка • Сессия 1 из 2"
    assert first.next_rest_hours == 72
    assert first.est_minutes == 20
    assert all(step.guide in EXERCISES for step in first.steps)
    finish(profile, state, first)
    assert state.mode == "DELOAD"
    assert state.deload_sessions_remaining == 1
    assert state.next_workout_at == NOW + timedelta(hours=72)

    second = build_workout(profile, state)
    assert second.subtitle == "Разгрузка • Сессия 2 из 2"
    outcome = finish(profile, state, second)
    assert state.mode == "NORMAL"
    assert state.microcycle_day == "A"
    assert "Разгрузка завершена" in outcome.message

    day_a = build_workout(profile, state)
    finish(profile, state, day_a)
    assert state.microcycle_day == "B"
    assert state.day_a_sets_count == 5
    assert state.day_a_target_volume == 120

    day_b = build_workout(profile, state)
    assert day_b.steps[4].name == "Отжимания с резинкой 15 кг"
    assert day_b.steps[4].sets == (12, 12, 12, 12)
    assert day_b.steps[4].rest_sec == 150
    finish(profile, state, day_b)
    assert state.microcycle_day == "C"

    day_c = build_workout(profile, state)
    assert day_c.steps[4].sets == (35, 35, 20)
    assert day_c.steps[4].rest_per_set == (240, 120, 0)
    assert day_c.next_rest_hours == 72
    finish(profile, state, day_c)
    assert state.mode == "NORMAL"
    assert state.microcycle_day == "A"
    assert state.weeks_without_deload == 1


def test_three_weeks_return_to_deload():
    profile, state = start()
    for _ in range(3):
        state.microcycle_day = "C"
        workout = build_workout(profile, state)
        finish(profile, state, workout)
    assert state.mode == "DELOAD"
    assert state.deload_sessions_remaining == 2
    assert state.weeks_without_deload == 0
    assert state.cycle_number == 2


def test_day_a_progression_yellow_and_blocks():
    profile, state = start()
    state.day_a_target_volume = 120
    state.day_a_sets_count = 5
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, pain={"elbow": 1})
    assert state.day_a_target_volume == 124
    assert state.min_target_rir == 2
    assert state.day_c_long_set_pct == 0.70
    assert RULE_0B_YELLOW_JOINT in outcome.rules

    profile, state = start()
    workout = build_workout(profile, state)
    finish(profile, state, workout, actual=(10, 10, 10, 10, 10, 10))
    assert state.day_a_target_volume == 114
    assert state.microcycle_day == "B"

    profile, state = start()
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, effort="limit")
    assert outcome.tech_fail is True
    assert state.day_a_target_volume == 114

    profile, state = start()
    state.day_a_target_volume = 120
    state.day_a_sets_count = 5
    workout = build_workout(profile, state)
    finish(profile, state, workout)
    assert state.day_a_target_volume == 127


def test_day_b_stays_banded_until_two_clean_weeks():
    profile, state = start()
    state.mode = "NORMAL"
    state.microcycle_day = "B"
    state.clean_pain_zero_sessions = 6
    state.injury.severity_zone = "YELLOW"
    locked = build_workout(profile, state)
    assert locked.steps[4].name == "Отжимания с резинкой 15 кг"

    state.injury.severity_zone = "GREEN"
    opened = build_workout(profile, state)
    assert opened.steps[4].name == "Отжимания (резинка / рюкзак)"

    state.injury.severity_zone = "YELLOW"
    state.day_c_long_set_pct = 0.90
    state.microcycle_day = "C"
    day_c = build_workout(profile, state)
    assert day_c.steps[4].sets[0] == 35


def test_red_stop_blocks_progression():
    profile, state = start()
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, pain={"elbow": 4})
    assert outcome.rules == (RULE_0A_RED_STOP,)
    assert outcome.headline == "Пауза для восстановления"
    assert state.mode == "MEDICAL_PAUSE"
    assert state.microcycle_day == "A"
    assert state.day_a_target_volume == 114
    assert state.next_workout_at is None
    assert state.morning_checkin_due_at == IRKUTSK_MORNING
    assert build_workout(profile, state).type == "MEDICAL_PAUSE"
    assert build_workout(profile, state).steps == ()

    profile, state = start()
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, pain={"shoulder": 2}, increased=True)
    assert RULE_0A_RED_STOP in outcome.rules
    assert "усиливалась" in outcome.message
    assert state.mode == "MEDICAL_PAUSE"


def test_concurrent_guard():
    profile, state = start(joints=("elbow",))
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, pain={"elbow": 2}, pullups=True)
    assert RULE_CONCURRENT_GUARD in outcome.rules
    assert "подтягиваний" in outcome.message
    assert state.microcycle_day == "B"

    profile, state = start()
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, abs=True)
    assert RULE_CONCURRENT_GUARD not in outcome.rules
    assert "пресс" in outcome.message

    profile, state = start(joints=("elbow",))
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, pain={"elbow": 2}, pullups_yesterday=True)
    assert RULE_CONCURRENT_GUARD in outcome.rules

    profile, state = start(joints=("elbow",))
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, pain={"elbow": 2}, abs_yesterday=True)
    assert RULE_CONCURRENT_GUARD in outcome.rules
    assert "пресс" in outcome.message

    profile, state = start()
    workout = build_workout(profile, state)
    outcome = finish(profile, state, workout, pain={"elbow": 4}, pullups=True)
    assert "подтягиваний" not in outcome.message


def test_morning_stiffness_red_and_clear():
    profile, state = start()
    workout = build_workout(profile, state)
    finish(profile, state, workout)
    assert state.last_rest_hours == 48
    assert state.next_workout_at == NOW + timedelta(hours=48)

    stiffness = apply_morning_checkin(profile, state, 0, True, NOW)
    assert stiffness.rules == (RULE_0B_YELLOW_JOINT,)
    assert state.last_rest_hours == 72
    assert state.next_workout_at == NOW + timedelta(hours=72)

    profile, state = start()
    state.last_session_pain = 1
    state.mode = "NORMAL"
    worsened = apply_morning_checkin(profile, state, 2, False, NOW)
    assert worsened.rules == (RULE_0A_RED_STOP,)
    assert state.mode == "MEDICAL_PAUSE"
    assert state.next_workout_at is None
    assert state.morning_checkin_due_at == IRKUTSK_MORNING

    still = apply_morning_checkin(profile, state, 2, False, NOW)
    assert still.cleared_pause is False
    assert state.mode == "MEDICAL_PAUSE"

    cleared = apply_morning_checkin(profile, state, 1, False, NOW)
    assert cleared.cleared_pause is True
    assert state.mode == "DELOAD"
    assert state.deload_sessions_remaining == 1
    assert state.injury.severity_zone == "YELLOW"
    assert state.min_target_rir == 2
    assert state.next_workout_at == NOW
    assert state.morning_checkin_due_at is None


def test_light_day_a_goes_to_c():
    profile, state = start()
    workout = build_workout(profile, state, override="DAY_A_LIGHT")
    assert workout.subtitle == "Лёгкий День A • Замена"
    assert workout.steps[4].sets == (15, 15, 15, 15)
    finish(profile, state, workout)
    assert state.microcycle_day == "C"
    assert state.day_a_target_volume == 114
