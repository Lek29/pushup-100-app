from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

RULE_0A_RED_STOP = "RULE_0A_RED_STOP"
RULE_0B_YELLOW_JOINT = "RULE_0B_YELLOW_JOINT"
RULE_CONCURRENT_GUARD = "RULE_CONCURRENT_GUARD"

_ZONES = ("wrist", "elbow", "shoulder", "lower_back", "left_arm")
_CLEAN_SESSIONS_FOR_TWO_WEEKS = 6
_YELLOW_PROGRESS = 1.035  # +3.5%, внутри шага +3–4%
_GREEN_PROGRESS = 1.06


@dataclass(frozen=True)
class Effort:
    key: str
    title: str
    description: str
    rpe: float
    rir: int
    tech_fail: bool


# Верх запаса из формулировок прототипа: 2–3 → 3, 1–2 → 2. «Легко» шире комфорта.
EFFORTS: dict[str, Effort] = {
    "easy": Effort("easy", "Легко", "Как разминка, запас ещё большой", 6.5, 4, False),
    "comfortable": Effort(
        "comfortable", "Комфортно", "Рабочий темп, в запасе 2–3 повторения", 7.5, 3, False
    ),
    "hard_clean": Effort(
        "hard_clean", "Тяжело, но чисто", "Впритык, в запасе 1–2 повторения", 8.5, 2, False
    ),
    "limit": Effort("limit", "На пределе", "Почти отказ или техника ломалась", 9.5, 0, True),
}


@dataclass
class InjuryFlags:
    wrist: bool = False
    elbow: bool = False
    shoulder: bool = False
    lower_back: bool = False
    left_arm: bool = False
    side: str = "right"
    severity_zone: str = "GREEN"


@dataclass(frozen=True)
class AthleteProfile:
    baseline_1set_max: int
    goal_1set_max: int
    sessions_per_week: int
    equipment: tuple[str, ...]
    joints: tuple[str, ...]
    pain_score: int
    side: str
    fatigued: bool
    weeks_without_deload: int
    concurrent_pullups: bool
    concurrent_abs: bool
    timezone: str


@dataclass
class AthleteState:
    mode: str
    deload_sessions_remaining: int
    microcycle_day: str
    cycle_number: int
    weeks_without_deload: int
    day_a_target_volume: int
    day_a_sets_count: int
    day_a_rest_sec: int
    day_b_variant: str
    day_c_long_set_pct: float
    clean_pain_zero_sessions: int
    min_target_rir: int
    injury: InjuryFlags
    last_rest_hours: int = 48
    next_workout_at: datetime | None = None
    morning_checkin_due_at: datetime | None = None
    last_session_id: int = 0
    last_session_pain: int = 0
    morning_checked_session_id: int | None = None


@dataclass(frozen=True)
class Zone:
    key: str
    label: str


@dataclass(frozen=True)
class WorkoutStep:
    id: str
    block: str
    name: str
    kind: str
    sets: tuple[int, ...]
    rest_sec: int
    sec_per_rep: float
    guide: str
    hint: str
    is_main: bool = False
    rest_per_set: tuple[int, ...] | None = None


@dataclass(frozen=True)
class Workout:
    type: str
    subtitle: str
    steps: tuple[WorkoutStep, ...]
    est_minutes: int
    next_rest_hours: int


@dataclass(frozen=True)
class SessionResult:
    effort: str = "comfortable"
    actual_sets: tuple[int, ...] | None = None
    pain_by_zone: dict[str, int] | None = None
    pain_increased: bool = False
    pullups: bool = False
    abs: bool = False
    pullups_yesterday: bool = False
    abs_yesterday: bool = False


@dataclass(frozen=True)
class SessionOutcome:
    headline: str
    message: str
    next_workout_label: str
    actual_total: int
    rest_hours: int
    rpe: float
    rir: int
    tech_fail: bool
    max_pain: int
    rules: tuple[str, ...]


@dataclass(frozen=True)
class MorningOutcome:
    rules: tuple[str, ...]
    cleared_pause: bool


def _utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def morning_due(now: datetime, tz_name: str) -> datetime:
    local = _utc(now).astimezone(ZoneInfo(tz_name))
    due = local.replace(hour=8, minute=0, second=0, microsecond=0)
    if local >= due:
        due += timedelta(days=1)
    return due.astimezone(UTC)


def _round_half_up(value: float) -> int:
    return int(value + 0.5) if value >= 0 else int(value - 0.5)


def _split_volume(total: int, count: int) -> tuple[int, ...]:
    base, rem = divmod(total, count)
    return tuple(base + (1 if i < rem else 0) for i in range(count))


def active_zones(state: AthleteState) -> tuple[Zone, ...]:
    flags = state.injury
    side = "Левое" if flags.side == "left" else "Правое"
    side_m = "Левый" if flags.side == "left" else "Правый"
    zones: list[Zone] = []
    if flags.shoulder:
        zones.append(Zone("shoulder", f"{side} плечо"))
    if flags.elbow:
        zones.append(Zone("elbow", f"{side_m} локоть"))
    if flags.wrist:
        zones.append(Zone("wrist", "Запястье"))
    if flags.lower_back:
        zones.append(Zone("lower_back", "Поясница"))
    if flags.left_arm:
        zones.append(Zone("left_arm", "Левое плечо / локоть"))
    return tuple(zones)


def extra_zones(state: AthleteState) -> tuple[Zone, ...]:
    flags = state.injury
    zones: list[Zone] = []
    if not flags.wrist:
        zones.append(Zone("wrist", "Запястье"))
    if not flags.lower_back:
        zones.append(Zone("lower_back", "Поясница"))
    if not flags.left_arm:
        zones.append(Zone("left_arm", "Левое плечо / локоть"))
    if not flags.shoulder:
        zones.append(Zone("shoulder", "Правое плечо"))
    if not flags.elbow:
        zones.append(Zone("elbow", "Правый локоть"))
    return tuple(zones)


def _est_minutes(steps: tuple[WorkoutStep, ...]) -> int:
    total = 0.0
    last_idx = len(steps) - 1
    for idx, step in enumerate(steps):
        for set_idx, value in enumerate(step.sets):
            total += value if step.kind == "timer" else value * step.sec_per_rep
            is_last = set_idx == len(step.sets) - 1
            if step.rest_per_set is not None and set_idx < len(step.rest_per_set):
                rest = step.rest_per_set[set_idx]
            elif not is_last:
                rest = step.rest_sec
            elif step.id == "w4" and idx < last_idx:
                rest = step.rest_sec
            else:
                rest = 0
            total += rest
    return max(5, _round_half_up(total / 60))


def _warmup() -> tuple[WorkoutStep, ...]:
    return (
        WorkoutStep(
            "w1",
            "РАЗМИНКА",
            "Суставная разминка",
            "timer",
            (120,),
            0,
            1,
            "warmup_joint",
            "Разомните запястья, локти и плечи",
        ),
        WorkoutStep(
            "w2",
            "РАЗМИНКА",
            "Разведения резинки",
            "reps",
            (15, 15),
            45,
            4,
            "band_pull_aparts",
            "1 слой ленты, ладони вверх",
        ),
        WorkoutStep(
            "w3",
            "РАЗМИНКА",
            "Планка с протракцией",
            "timer",
            (25,),
            25,
            1,
            "plank_protraction",
            "Выталкивайте лопатки вверх",
        ),
        WorkoutStep(
            "w4",
            "РАЗМИНКА",
            "Подводящий подход",
            "reps",
            (8,),
            90,
            3.2,
            "warmup_pushup",
            "Медленно, проверьте правое плечо и локоть",
        ),
    )


def _cooldown() -> tuple[WorkoutStep, ...]:
    return (
        WorkoutStep(
            "p1",
            "ПРОФИЛАКТИКА",
            "Тяга резинки к лицу",
            "reps",
            (15, 15),
            60,
            4,
            "face_pulls",
            "1 слой ленты, темп 1-1-2-0",
        ),
        WorkoutStep(
            "c1",
            "ЗАМИНКА",
            "Растяжка грудных",
            "timer",
            (30, 30),
            10,
            1,
            "stretch",
            "Левая и правая сторона по 30 сек",
        ),
    )


def _main_reps(
    name: str,
    sets: tuple[int, ...],
    rest_sec: int,
    sec_per_rep: float,
    guide: str,
    hint: str,
    rest_per_set: tuple[int, ...] | None = None,
) -> WorkoutStep:
    return WorkoutStep(
        "main",
        "РАБОТА",
        name,
        "reps",
        sets,
        rest_sec,
        sec_per_rep,
        guide,
        hint,
        True,
        rest_per_set,
    )


def build_workout(
    profile: AthleteProfile,
    state: AthleteState,
    override: str | None = None,
) -> Workout:
    kind = override
    if kind is None:
        if state.mode == "MEDICAL_PAUSE":
            kind = "MEDICAL_PAUSE"
        elif state.mode == "DELOAD":
            kind = "DELOAD"
        else:
            kind = "DAY_" + state.microcycle_day

    if kind == "MEDICAL_PAUSE":
        return Workout("MEDICAL_PAUSE", "Пауза для восстановления", (), 0, 0)

    next_rest = 48
    if kind == "DELOAD":
        session_no = min(2, max(1, 3 - state.deload_sessions_remaining))
        subtitle = f"Разгрузка • Сессия {session_no} из 2"
        next_rest = 72
        main = _main_reps(
            "Классические отжимания",
            (15, 15, 15, 15),
            120,
            3.2,
            "classic_pushups",
            "Выполните подход и нажмите на кнопку Готово",
        )
    elif kind in ("DAY_A", "DAY_A_LIGHT"):
        light = kind == "DAY_A_LIGHT"
        subtitle = "Лёгкий День A • Замена" if light else f"Цикл {state.cycle_number} • День A"
        sets = (
            (15, 15, 15, 15)
            if light
            else _split_volume(state.day_a_target_volume, state.day_a_sets_count)
        )
        main = _main_reps(
            "Классические отжимания",
            sets,
            state.day_a_rest_sec or 120,
            3.2,
            "classic_pushups",
            "Выполните подход и нажмите на кнопку Готово",
        )
    elif kind == "DAY_B":
        # 6 чистых сессий = 2 недели микроцикла A-B-C.
        unlocked = (
            state.clean_pain_zero_sessions >= _CLEAN_SESSIONS_FOR_TWO_WEEKS
            and state.injury.severity_zone != "YELLOW"
        )
        subtitle = f"Цикл {state.cycle_number} • День B (Сила)"
        banded = state.day_b_variant == "banded_pushup_15kg"
        if unlocked and banded:
            name = "Отжимания (резинка / рюкзак)"
        elif banded:
            name = "Отжимания с резинкой 15 кг"
        else:
            name = "Классические отжимания"
        main = _main_reps(
            name,
            (12, 12, 12, 12),
            150,
            4.2,
            "banded_pushups" if banded else "classic_pushups",
            "Цель 10–12 повт., пауза 1 сек внизу",
        )
    else:
        subtitle = f"Цикл {state.cycle_number} • День C (Ёмкость)"
        next_rest = 72
        pct = state.day_c_long_set_pct or 0.70
        if state.injury.severity_zone == "YELLOW":
            pct = min(pct, 0.70)
        long_set = _round_half_up(profile.baseline_1set_max * pct)
        main = _main_reps(
            "Классические отжимания",
            (long_set, long_set, 20),
            240,
            2.8,
            "classic_pushups",
            "Длинные подходы, сохраняйте чистую технику",
            (240, 120, 0),
        )

    steps = _warmup() + (main,) + _cooldown()
    return Workout(kind, subtitle, steps, _est_minutes(steps), next_rest)


def _apply_yellow(state: AthleteState) -> None:
    state.injury.severity_zone = "YELLOW"
    state.day_b_variant = "banded_pushup_15kg"
    state.day_c_long_set_pct = 0.70
    state.min_target_rir = 2


def _apply_red(state: AthleteState) -> None:
    state.mode = "MEDICAL_PAUSE"
    state.injury.severity_zone = "RED"
    state.min_target_rir = 2
    state.next_workout_at = None


def _needs_morning(state: AthleteState, max_pain: int, pain_increased: bool) -> bool:
    return (
        max_pain > 0
        or pain_increased
        or state.injury.severity_zone in ("YELLOW", "RED")
        or state.mode == "MEDICAL_PAUSE"
    )


def complete_session(
    profile: AthleteProfile,
    state: AthleteState,
    workout: Workout,
    result: SessionResult,
    now: datetime,
) -> SessionOutcome:
    main = next((step for step in workout.steps if step.is_main), None)
    target_sets = main.sets if main else ()
    actual = result.actual_sets if result.actual_sets is not None else target_sets
    target_total = sum(target_sets)
    actual_total = sum(actual)
    effort = EFFORTS.get(result.effort) or EFFORTS["comfortable"]
    pain_map = {key: int(value) for key, value in (result.pain_by_zone or {}).items()}

    max_pain = 0
    elbow_pain = 0
    for zone, value in pain_map.items():
        score = value if value > 0 else 0
        max_pain = max(max_pain, score)
        if zone == "elbow":
            elbow_pain = score
        if score > 0 and zone in _ZONES:
            setattr(state.injury, zone, True)

    if max_pain == 0:
        state.clean_pain_zero_sessions += 1
    else:
        state.clean_pain_zero_sessions = 0

    rest_hours = workout.next_rest_hours or 48
    headline = "Отличная тренировка!"
    message = ""
    next_label = ""
    rules: list[str] = []
    red = max_pain >= 4 or result.pain_increased

    if red:
        _apply_red(state)
        rules.append(RULE_0A_RED_STOP)
        headline = "Пауза для восстановления"
        message = (
            "Боль усиливалась от подхода к подходу — ставим жимовые сессии на паузу "
            "до полного восстановления."
            if result.pain_increased
            else "Лучше дать суставу покой и не делать отжимания, пока боль полностью не уйдёт."
        )
        next_label = "Вернёмся к тренировкам после снижения боли"
    else:
        if 1 <= max_pain <= 3:
            _apply_yellow(state)
            rules.append(RULE_0B_YELLOW_JOINT)
        elif state.clean_pain_zero_sessions >= _CLEAN_SESSIONS_FOR_TWO_WEEKS:
            state.injury.severity_zone = "GREEN"
            state.min_target_rir = 1

        if workout.type == "DELOAD":
            state.deload_sessions_remaining = max(0, state.deload_sessions_remaining - 1)
            rest_hours = 72
            if state.deload_sessions_remaining == 0:
                state.mode = "NORMAL"
                state.microcycle_day = "A"
                next_label = f"Цикл {state.cycle_number} • День A (Объём)"
                message = (
                    f"Разгрузка завершена! Отдохните {rest_hours} часа "
                    "перед стартом рабочего цикла."
                )
            else:
                next_label = "Разгрузка • Сессия 2 из 2"
                message = f"Отдохните {rest_hours} часа для полного восстановления суставов."
        elif workout.type == "DAY_A":
            clean = (
                actual_total >= target_total
                and effort.rpe <= 8.5
                and max_pain <= 1
                and not effort.tech_fail
            )
            if clean:
                if state.day_a_sets_count == 6 and state.day_a_target_volume <= 114:
                    state.day_a_sets_count = 5
                    state.day_a_target_volume = 120
                else:
                    yellow = state.injury.severity_zone == "YELLOW"
                    mult = _YELLOW_PROGRESS if yellow else _GREEN_PROGRESS
                    state.day_a_target_volume = _round_half_up(state.day_a_target_volume * mult)
            state.microcycle_day = "B"
            next_label = f"Цикл {state.cycle_number} • День B (Сила с резинкой)"
            message = (
                f"Отдохните {rest_hours} часов. "
                "Следующая тренировка — силовая с резинкой 15 кг."
            )
        elif workout.type in ("DAY_B", "DAY_A_LIGHT"):
            state.microcycle_day = "C"
            next_label = f"Цикл {state.cycle_number} • День C (Длинные подходы)"
            message = f"Отдохните {rest_hours} часов перед днём длинных подходов."
        elif workout.type == "DAY_C":
            state.weeks_without_deload += 1
            rest_hours = 72
            if state.weeks_without_deload >= 3:
                state.mode = "DELOAD"
                state.deload_sessions_remaining = 2
                state.weeks_without_deload = 0
                state.cycle_number += 1
                next_label = "Разгрузка • Сессия 1 из 2"
                message = (
                    f"3 недели цикла позади! Отдохните {rest_hours} часа, далее плановая разгрузка."
                )
            else:
                state.microcycle_day = "A"
                next_label = f"Цикл {state.cycle_number} • День A (Объём)"
                message = f"Неделя закрыта! Отдохните {rest_hours} часа перед новым Днём A."

        pullups = result.pullups or result.pullups_yesterday
        press = result.abs or result.abs_yesterday
        if elbow_pain >= 2 and (pullups or press):
            rules.append(RULE_CONCURRENT_GUARD)
        if pullups and elbow_pain >= 2:
            message += (
                " Из-за нагрузки на локоть после подтягиваний День B можно сдвинуть "
                "на 24 ч или заменить лёгким Днём A."
            )
        if press:
            message += " Напоминание: в следующие дни пресс лучше делать строго после отжиманий."

    state.last_rest_hours = rest_hours
    state.last_session_pain = max_pain
    state.last_session_id += 1
    state.morning_checked_session_id = None
    clock = _utc(now)
    if state.mode == "MEDICAL_PAUSE":
        state.next_workout_at = None
    else:
        state.next_workout_at = clock + timedelta(hours=rest_hours)
    state.morning_checkin_due_at = (
        morning_due(clock, profile.timezone)
        if _needs_morning(state, max_pain, result.pain_increased)
        else None
    )
    return SessionOutcome(
        headline,
        message,
        next_label,
        actual_total,
        rest_hours,
        effort.rpe,
        effort.rir,
        effort.tech_fail,
        max_pain,
        tuple(rules),
    )


def apply_morning_checkin(
    profile: AthleteProfile,
    state: AthleteState,
    pain_score: int,
    stiffness_worse: bool,
    now: datetime,
) -> MorningOutcome:
    rules: list[str] = []
    cleared = False
    increased = pain_score > state.last_session_pain
    red = pain_score >= 4 or increased
    clock = _utc(now)

    if red:
        _apply_red(state)
        rules.append(RULE_0A_RED_STOP)
    elif state.mode == "MEDICAL_PAUSE" and pain_score <= 1:
        state.mode = "DELOAD"
        state.deload_sessions_remaining = 1
        _apply_yellow(state)
        state.next_workout_at = clock
        cleared = True
    elif stiffness_worse and state.mode != "MEDICAL_PAUSE":
        rules.append(RULE_0B_YELLOW_JOINT)
        if state.last_rest_hours < 72 and state.next_workout_at is not None:
            extra = 72 - state.last_rest_hours
            state.next_workout_at = state.next_workout_at + timedelta(hours=extra)
            state.last_rest_hours = 72

    if state.mode == "MEDICAL_PAUSE":
        state.morning_checkin_due_at = morning_due(clock, profile.timezone)
    else:
        state.morning_checkin_due_at = None

    state.morning_checked_session_id = state.last_session_id
    state.last_session_pain = pain_score
    return MorningOutcome(tuple(rules), cleared)
