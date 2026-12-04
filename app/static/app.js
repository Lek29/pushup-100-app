const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
const SESSION_KEY = "pushup100_open_session";
const SOUND_KEY = "pushup100_sound";

const EFFORT_OPTIONS = [
  { key: "easy", title: "Легко", desc: "Как разминка, запас ещё большой" },
  { key: "comfortable", title: "Комфортно", desc: "Рабочий темп, в запасе 2–3 повторения" },
  { key: "hard_clean", title: "Тяжело, но чисто", desc: "Впритык, в запасе 1–2 повторения" },
  { key: "limit", title: "На пределе", desc: "Почти отказ или техника ломалась" },
];

const MAX_CHOICES = [10, 15, 20, 25, 30, 40, 50];
const GOAL_CHOICES = [20, 30, 50, 75, 100];
const WEEK_CHOICES = [2, 3, 4, 5];
const EQUIPMENT_CHOICES = [
  { id: "band", label: "Резинка" },
  { id: "backpack", label: "Рюкзак" },
];
const JOINT_CHOICES = [
  { id: "wrist", label: "Запястье" },
  { id: "elbow", label: "Локоть" },
  { id: "shoulder", label: "Плечо" },
  { id: "lower_back", label: "Поясница" },
  { id: "left_arm", label: "Левая рука" },
];

let audioCtx = null;
let toastTimer = null;
let soundOn = localStorage.getItem(SOUND_KEY) !== "0";
let guides = {};
let server = null;
let me = null;

const draft = {
  baseline_1set_max: null,
  goal_1set_max: null,
  sessions_per_week: null,
  equipment: [],
  joints: [],
  fatigued: false,
  pain_score: 0,
};

const ui = {
  screen: "loading",
  onboardStep: 0,
  gateError: "",
  workout: null,
  zones: [],
  extraZones: [],
  stepIdx: 0,
  setIdx: 0,
  phase: "WORK",
  inputReps: 15,
  doneByStep: {},
  initialSec: 0,
  leftSec: 0,
  running: false,
  halfPlayed: false,
  intervalId: null,
  guideOpen: false,
  guideKeyOverride: null,
  planOpen: false,
  settingsOpen: false,
  testSignalLabel: "",
  effortKey: "comfortable",
  painMap: {},
  painWorsened: false,
  showExtraZones: false,
  showNoPainExpanded: false,
  ctxPullups: false,
  ctxAbs: false,
  summary: null,
};

function initTelegram() {
  try {
    if (!tg) return;
    tg.ready();
    tg.expand();
    if (typeof tg.setHeaderColor === "function") tg.setHeaderColor("#121212");
    if (typeof tg.setBackgroundColor === "function") tg.setBackgroundColor("#121212");
  } catch (e) {}
}

function unlockAudio() {
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    if (!audioCtx) audioCtx = new AC();
    if (audioCtx.state === "suspended") audioCtx.resume();
  } catch (e) {}
}

function haptic(type = "light") {
  try {
    if (tg && tg.HapticFeedback) {
      if (type === "success" || type === "warning") tg.HapticFeedback.notificationOccurred(type);
      else tg.HapticFeedback.impactOccurred(type);
      return;
    }
    if (navigator.vibrate) {
      if (type === "double") navigator.vibrate([55, 70, 90]);
      else if (type === "medium") navigator.vibrate(25);
      else navigator.vibrate(14);
    }
  } catch (e) {}
}

function playTone(freq, startOffset, duration, volume = 0.22, wave = "sine") {
  if (!soundOn) return;
  unlockAudio();
  if (!audioCtx) return;
  try {
    const now = audioCtx.currentTime + startOffset;
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.type = wave;
    osc.frequency.setValueAtTime(freq, now);
    gain.gain.setValueAtTime(0.001, now);
    gain.gain.exponentialRampToValueAtTime(volume, now + 0.015);
    gain.gain.exponentialRampToValueAtTime(0.001, now + duration);
    osc.connect(gain);
    gain.connect(audioCtx.destination);
    osc.start(now);
    osc.stop(now + duration + 0.02);
  } catch (e) {}
}

function playHalfwaySignal() {
  playTone(660, 0, 0.11, 0.2);
  playTone(660, 0.16, 0.11, 0.2);
  haptic("light");
}

function playCountdownTick() {
  playTone(880, 0, 0.07, 0.22, "triangle");
  haptic("light");
}

function playFinishSignal() {
  playTone(523.25, 0, 0.14, 0.24);
  playTone(659.25, 0.13, 0.14, 0.24);
  playTone(783.99, 0.26, 0.34, 0.28);
  haptic("double");
}

function showToast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 2200);
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.body) headers["Content-Type"] = "application/json";
  if (tg && tg.initData) headers["X-Telegram-Init-Data"] = tg.initData;
  const response = await fetch(path, { ...options, headers });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.detail || "request failed");
    error.status = response.status;
    error.detail = data.detail;
    throw error;
  }
  return data;
}

function readDraft() {
  try {
    return JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
  } catch (e) {
    return null;
  }
}

function persistSession() {
  if (!ui.workout) return;
  localStorage.setItem(SESSION_KEY, JSON.stringify({
    type: ui.workout.type,
    stepIdx: ui.stepIdx,
    setIdx: ui.setIdx,
    phase: ui.phase,
    inputReps: ui.inputReps,
    doneByStep: ui.doneByStep,
    leftSec: ui.leftSec,
    initialSec: ui.initialSec,
  }));
}

function clearDraft() {
  localStorage.removeItem(SESSION_KEY);
}

function adaptWorkout(workout) {
  return {
    type: workout.type,
    subtitle: workout.subtitle,
    estMinutes: workout.est_minutes,
    nextRestHours: workout.next_rest_hours,
    steps: (workout.steps || []).map((step) => ({
      id: step.id,
      block: step.block,
      name: step.name,
      kind: step.kind,
      sets: step.sets,
      restSec: step.rest_sec,
      guide: step.guide,
      hint: step.hint,
      isMain: step.is_main,
      restPerSet: step.rest_per_set,
    })),
  };
}

function applyPayload(payload, keepProgress) {
  server = payload;
  guides = payload.guides || {};
  ui.zones = payload.zones || [];
  ui.extraZones = payload.extra_zones || [];
  ui.workout = adaptWorkout(payload.workout || { steps: [] });
  if (keepProgress) return;
  const draftState = readDraft();
  const steps = ui.workout.steps;
  const draftOk = draftState
    && draftState.type === ui.workout.type
    && !payload.medical_pause
    && draftState.stepIdx < steps.length;
  if (draftOk) {
    ui.stepIdx = draftState.stepIdx;
    ui.setIdx = draftState.setIdx;
    ui.doneByStep = draftState.doneByStep || {};
    ui.phase = draftState.phase || "WORK";
    ui.inputReps = draftState.inputReps;
    ui.leftSec = draftState.leftSec || 0;
    ui.initialSec = draftState.initialSec || ui.leftSec;
    ui.running = false;
  } else {
    clearDraft();
    ui.stepIdx = 0;
    ui.setIdx = 0;
    ui.doneByStep = {};
    ui.phase = "WORK";
    ui.running = false;
    if (!payload.medical_pause && steps.length) prepareCurrentSet();
  }
  ui.screen = "workout";
}

function clearTimer() {
  if (ui.intervalId) {
    clearInterval(ui.intervalId);
    ui.intervalId = null;
  }
  ui.running = false;
}

function startCountdown(seconds, isRestPhase) {
  clearTimer();
  ui.initialSec = seconds;
  ui.leftSec = seconds;
  ui.halfPlayed = false;
  ui.running = true;
  ui.intervalId = setInterval(() => {
    ui.leftSec -= 1;
    if (isRestPhase) {
      const halfPoint = Math.floor(ui.initialSec / 2);
      if (!ui.halfPlayed && ui.initialSec >= 12 && ui.leftSec === halfPoint && ui.leftSec > 5) {
        ui.halfPlayed = true;
        playHalfwaySignal();
      } else if (ui.leftSec <= 5 && ui.leftSec >= 1) {
        playCountdownTick();
      }
    } else if (ui.leftSec <= 3 && ui.leftSec >= 1) {
      playCountdownTick();
    }
    if (ui.leftSec <= 0) {
      ui.leftSec = 0;
      clearTimer();
      playFinishSignal();
      if (isRestPhase) {
        advanceAfterRest();
        return;
      }
      showToast("Время вышло — нажмите ГОТОВО");
    }
    persistSession();
    render();
  }, 1000);
  persistSession();
  render();
}

function toggleTimerPause() {
  unlockAudio();
  if (ui.running) {
    clearTimer();
    haptic("light");
    persistSession();
    render();
    return;
  }
  if (ui.leftSec <= 0) return;
  const isRest = ui.phase === "REST";
  ui.running = true;
  haptic("light");
  ui.intervalId = setInterval(() => {
    ui.leftSec -= 1;
    if (isRest) {
      const halfPoint = Math.floor(ui.initialSec / 2);
      if (!ui.halfPlayed && ui.initialSec >= 12 && ui.leftSec === halfPoint && ui.leftSec > 5) {
        ui.halfPlayed = true;
        playHalfwaySignal();
      } else if (ui.leftSec <= 5 && ui.leftSec >= 1) {
        playCountdownTick();
      }
    }
    if (ui.leftSec <= 0) {
      ui.leftSec = 0;
      clearTimer();
      playFinishSignal();
      if (isRest) {
        advanceAfterRest();
        return;
      }
    }
    persistSession();
    render();
  }, 1000);
  render();
}

function adjustTimer(delta) {
  unlockAudio();
  ui.leftSec = Math.max(0, ui.leftSec + delta);
  if (ui.leftSec > ui.initialSec) ui.initialSec = ui.leftSec;
  haptic("light");
  persistSession();
  render();
}

function prepareCurrentSet() {
  clearTimer();
  const step = ui.workout.steps[ui.stepIdx];
  if (!step) return;
  ui.phase = "WORK";
  if (step.kind === "timer") {
    ui.initialSec = step.sets[ui.setIdx];
    ui.leftSec = step.sets[ui.setIdx];
  } else {
    ui.inputReps = step.sets[ui.setIdx];
  }
}

function onCompleteSet() {
  unlockAudio();
  clearTimer();
  const step = ui.workout.steps[ui.stepIdx];
  if (!ui.doneByStep[step.id]) ui.doneByStep[step.id] = [];
  ui.doneByStep[step.id][ui.setIdx] = step.kind === "timer" ? step.sets[ui.setIdx] : ui.inputReps;
  haptic("medium");
  const hasMoreSets = ui.setIdx < step.sets.length - 1;
  let restSec = 0;
  if (step.restPerSet && typeof step.restPerSet[ui.setIdx] === "number") {
    restSec = step.restPerSet[ui.setIdx];
  } else if (hasMoreSets) {
    restSec = step.restSec || 0;
  } else if (step.id === "w4" && step.restSec > 0) {
    restSec = step.restSec;
  }
  if (restSec > 0 && (hasMoreSets || step.id === "w4")) {
    ui.phase = "REST";
    startCountdown(restSec, true);
    return;
  }
  if (hasMoreSets) {
    ui.setIdx += 1;
    prepareCurrentSet();
    persistSession();
    render();
    return;
  }
  nextStepOrFinish();
}

function advanceAfterRest() {
  clearTimer();
  const step = ui.workout.steps[ui.stepIdx];
  if (ui.setIdx < step.sets.length - 1) {
    ui.setIdx += 1;
    prepareCurrentSet();
    persistSession();
    render();
    return;
  }
  nextStepOrFinish();
}

function nextStepOrFinish() {
  if (ui.stepIdx < ui.workout.steps.length - 1) {
    ui.stepIdx += 1;
    ui.setIdx = 0;
    prepareCurrentSet();
    persistSession();
    render();
    return;
  }
  openPostWorkout();
}

function openPostWorkout() {
  clearTimer();
  ui.effortKey = "comfortable";
  ui.painMap = {};
  ui.painWorsened = false;
  ui.showExtraZones = false;
  ui.showNoPainExpanded = false;
  ui.ctxPullups = false;
  ui.ctxAbs = false;
  ui.screen = "post";
  haptic("success");
  render();
}

function fmtTime(sec) {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function testAllSignals() {
  unlockAudio();
  ui.testSignalLabel = "1/3: Середина отдыха";
  render();
  playHalfwaySignal();
  setTimeout(() => {
    ui.testSignalLabel = "2/3: Тик последних 5 сек";
    render();
    playCountdownTick();
  }, 950);
  setTimeout(() => {
    ui.testSignalLabel = "3/3: Окончание отдыха";
    render();
    playFinishSignal();
  }, 1800);
  setTimeout(() => {
    ui.testSignalLabel = "";
    render();
  }, 2900);
}

const PUSHUP_SVG = `<svg width="34" height="34" viewBox="0 0 64 64" fill="none" stroke="currentColor" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round">
  <circle cx="48" cy="24" r="4.5" fill="currentColor" stroke="none"/>
  <path d="M12 42 L42 29 L46 39 L46 44"/>
  <path d="M8 46 H56" stroke-opacity="0.28" stroke-width="2.5"/>
</svg>`;

function gearSvg() {
  return `<svg width="21" height="21" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
    <path stroke-linecap="round" stroke-linejoin="round" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"/>
    <path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/>
  </svg>`;
}

function render() {
  const root = document.getElementById("app");
  if (!root) return;
  let html = "";
  if (ui.screen === "password") html = renderPassword();
  else if (ui.screen === "onboarding") html = renderOnboarding();
  else if (server && server.medical_pause && ui.screen === "workout") html = renderMedicalPauseScreen();
  else if (ui.screen === "workout") html = renderWorkoutScreen();
  else if (ui.screen === "post") html = renderPostWorkoutScreen();
  else if (ui.screen === "summary") html = renderSummaryScreen();
  else html = `<div class="page-pad"><p style="color:var(--muted)">Загрузка…</p></div>`;
  if (ui.settingsOpen) html += renderSettingsModal();
  root.innerHTML = html;
}

function renderPassword() {
  return `
    <div class="page-pad" style="justify-content:center;">
      <div class="hero-badge">${PUSHUP_SVG}</div>
      <h1 style="font-size:28px; margin:0 0 8px;">Вход</h1>
      <p style="color:var(--muted); margin:0 0 18px;">Пароль от тренировки</p>
      <input id="password" class="text-input" type="password" autocomplete="current-password" placeholder="Пароль" onkeydown="if(event.key==='Enter')submitPassword()">
      <p class="gate-error">${esc(ui.gateError)}</p>
      <button class="primary-cta" onclick="submitPassword()">Войти</button>
    </div>
  `;
}

function choiceButton(label, selected, onclick) {
  return `<button class="effort-card ${selected ? "selected" : ""}" onclick="${onclick}">
    <div class="effort-name">${esc(label)}</div>
  </button>`;
}

function renderOnboarding() {
  const step = ui.onboardStep;
  let body = "";
  let title = "";
  if (step === 0) {
    title = "Максимум за 1 подход";
    body = `<div class="choice-list">${MAX_CHOICES.map((n) => choiceButton(
      String(n),
      draft.baseline_1set_max === n,
      `pickOnboard('baseline_1set_max', ${n}, true)`,
    )).join("")}</div>`;
  } else if (step === 1) {
    title = "Цель";
    body = `<div class="choice-list">${GOAL_CHOICES.map((n) => choiceButton(
      String(n),
      draft.goal_1set_max === n,
      `pickOnboard('goal_1set_max', ${n}, true)`,
    )).join("")}</div>`;
  } else if (step === 2) {
    title = "Сколько раз в неделю";
    body = `<div class="choice-list">${WEEK_CHOICES.map((n) => choiceButton(
      `${n}`,
      draft.sessions_per_week === n,
      `pickOnboard('sessions_per_week', ${n}, true)`,
    )).join("")}</div>`;
  } else if (step === 3) {
    title = "Инвентарь";
    body = `<div class="choice-list">${EQUIPMENT_CHOICES.map((item) => choiceButton(
      item.label,
      draft.equipment.includes(item.id),
      `toggleList('equipment', '${item.id}')`,
    )).join("")}</div>
      <button class="primary-cta" onclick="nextOnboard()">Дальше</button>`;
  } else {
    title = "Суставы и усталость";
    body = `<div class="choice-list">${JOINT_CHOICES.map((item) => choiceButton(
      item.label,
      draft.joints.includes(item.id),
      `toggleList('joints', '${item.id}')`,
    )).join("")}
      ${choiceButton("Есть усталость", draft.fatigued, "draft.fatigued = !draft.fatigued; render();")}
      ${choiceButton("Боли нет", draft.pain_score === 0, "draft.pain_score = 0; render();")}
      ${choiceButton("Боль 2", draft.pain_score === 2, "draft.pain_score = 2; render();")}
      ${choiceButton("Боль 4", draft.pain_score === 4, "draft.pain_score = 4; render();")}
    </div>
      <p class="gate-error">${esc(ui.gateError)}</p>
      <button class="primary-cta" onclick="submitOnboarding()">Начать</button>`;
  }
  return `
    <div class="page-pad">
      <div style="font-size:12px; font-weight:700; color:var(--accent); letter-spacing:0.06em;">ШАГ ${step + 1} ИЗ 5</div>
      <h1 style="font-size:26px; margin:6px 0 16px;">${title}</h1>
      ${body}
    </div>
  `;
}

function renderMedicalPauseScreen() {
  return `
    <div class="topbar">
      <div style="width:40px"></div>
      <div class="topbar-center">
        <div class="topbar-title">ТРЕНИРОВКА</div>
        <div class="topbar-sub">Пауза восстановления</div>
      </div>
      <button class="icon-btn" onclick="openSettings()" aria-label="Настройки">${gearSvg()}</button>
    </div>
    <div class="main-card" style="justify-content:center; text-align:center; padding-bottom:40px;">
      <div class="hero-badge">${PUSHUP_SVG}</div>
      <h2 style="font-size:22px; margin:0 0 10px;">Дайте суставу отдохнуть</h2>
      <p style="font-size:14px; color:var(--muted); line-height:1.5; max-width:290px; margin:0 0 28px;">
        В прошлый раз была отмечена заметная боль. Жимовые тренировки временно на паузе, пока дискомфорт не уйдёт.
      </p>
      <button class="primary-cta" style="max-width:300px;" onclick="clearMedicalPause()">
        Боль ушла, проверить готовность
      </button>
    </div>
  `;
}

function renderWorkoutScreen() {
  const w = ui.workout;
  const step = w.steps[ui.stepIdx];
  if (!step) return `<div class="page-pad"><p>Нет этапов</p></div>`;
  const doneArr = ui.doneByStep[step.id] || [];
  const totalTarget = step.sets.reduce((a, b) => a + b, 0);
  const totalDone = doneArr.reduce((a, b) => a + (b || 0), 0);
  const isRest = ui.phase === "REST";
  const isTimer = step.kind === "timer";
  const statusText = isRest ? "ОТДЫХ" : step.block;
  const isLastSetOfStep = ui.setIdx >= step.sets.length - 1;
  const nextStep = (isRest && isLastSetOfStep && w.steps[ui.stepIdx + 1]) ? w.steps[ui.stepIdx + 1] : null;
  const cardStep = nextStep || step;
  const cardGuide = guides[cardStep.guide] || { short: cardStep.hint || "" };
  const cardEyebrow = nextStep ? "ДАЛЕЕ" : (isRest ? "СЛЕДУЮЩИЙ ПОДХОД" : `${ui.stepIdx + 1} из ${w.steps.length}`);
  const modalStep = ui.guideKeyOverride
    ? (w.steps.find((s) => s.guide === ui.guideKeyOverride) || cardStep)
    : cardStep;
  const modalGuide = guides[ui.guideKeyOverride || modalStep.guide] || cardGuide;
  const radius = 102;
  const circumference = 2 * Math.PI * radius;
  const progress = ui.initialSec > 0 ? ui.leftSec / ui.initialSec : 0;
  const dashOffset = circumference * (1 - progress);
  const activeZones = ui.zones.map((z) => z.label.toLowerCase()).join(" и ");

  return `
    <div class="topbar">
      <button class="icon-btn" onclick="togglePlan()" aria-label="План тренировки">
        <svg width="21" height="21" fill="none" stroke="currentColor" stroke-width="2.1" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" d="M4 6h16M4 12h16M4 18h10"/>
        </svg>
      </button>
      <div class="topbar-center">
        <div class="topbar-title">ТРЕНИРОВКА</div>
        <div class="topbar-sub">
          <span>${esc(w.subtitle)}</span>
          <span class="time-pill">⏱ ~${w.estMinutes} мин</span>
        </div>
      </div>
      <button class="icon-btn" onclick="openSettings()" aria-label="Настройки">${gearSvg()}</button>
    </div>
    ${server && server.morning_checkin_pending ? `
      <div class="morning-banner">
        <div class="morning-text">Как ${esc(activeZones || "суставы")} сегодня?</div>
        <div class="morning-actions">
          <button class="mini-pill" onclick="handleMorningCheck(false)">Нормально</button>
          <button class="mini-pill warn" onclick="handleMorningCheck(true)">Скованность</button>
        </div>
      </div>
    ` : ""}
    <div class="main-card">
      <div class="hero-badge">${PUSHUP_SVG}</div>
      <div class="sets-line">
        ${step.sets.map((val, idx) => {
          const isDone = typeof doneArr[idx] === "number";
          const isCurrent = idx === ui.setIdx && !isRest;
          const label = isTimer ? fmtTime(isDone ? doneArr[idx] : val) : (isDone ? doneArr[idx] : val);
          const cls = isCurrent ? "active" : isDone ? "done" : "";
          return `<span class="set-num ${cls}">${label}</span>`;
        }).join("")}
      </div>
      <div class="volume-line">
        ${isTimer
          ? `ПОДХОД: <span>${ui.setIdx + 1}</span> / ${step.sets.length}`
          : `СДЕЛАНО: <span>${totalDone}</span> / ВСЕГО: ${totalTarget}`}
      </div>
      <div class="status-label ${isRest ? "rest" : ""}">${statusText}</div>
      ${isRest ? `
        <div class="orb-zone">
          <button class="flank-btn small-text" onclick="adjustTimer(-15)">-15с</button>
          <div class="orb-wrap">
            <svg class="progress-ring" viewBox="0 0 214 214">
              <circle class="progress-ring-bg" cx="107" cy="107" r="${radius}"></circle>
              <circle class="progress-ring-fg" cx="107" cy="107" r="${radius}"
                stroke-dasharray="${circumference}"
                stroke-dashoffset="${dashOffset}"></circle>
            </svg>
            <button class="orb-btn rest-mode" onclick="toggleTimerPause()">
              <div class="orb-value timer-text">${fmtTime(ui.leftSec)}</div>
              <div class="orb-sub">${ui.running ? "ОТДЫХ" : "ПАУЗА"}</div>
            </button>
          </div>
          <button class="flank-btn small-text" onclick="adjustTimer(15)">+15с</button>
        </div>
        <button class="secondary-action" onclick="advanceAfterRest()">Пропустить отдых →</button>
      ` : isTimer ? `
        <div class="orb-zone">
          <button class="flank-btn small-text" onclick="adjustTimer(-10)">-10с</button>
          <div class="orb-wrap">
            <svg class="progress-ring" viewBox="0 0 214 214">
              <circle class="progress-ring-bg" cx="107" cy="107" r="${radius}"></circle>
              <circle class="progress-ring-fg" cx="107" cy="107" r="${radius}"
                stroke-dasharray="${circumference}"
                stroke-dashoffset="${dashOffset}"></circle>
            </svg>
            <button class="orb-btn ${ui.running ? "rest-mode" : ""}" onclick="toggleTimerPause()">
              <div class="orb-value timer-text">${fmtTime(ui.leftSec)}</div>
              <div class="orb-sub">${ui.running ? "ПАУЗА" : "СТАРТ"}</div>
            </button>
          </div>
          <button class="flank-btn small-text" onclick="adjustTimer(10)">+10с</button>
        </div>
        <button class="secondary-action" onclick="onCompleteSet()">Готово, дальше →</button>
      ` : `
        <div class="orb-zone">
          <button class="flank-btn" onclick="changeReps(-1)" aria-label="Меньше">−</button>
          <div class="orb-wrap">
            <button class="orb-btn" onclick="onCompleteSet()">
              <div class="orb-value">${ui.inputReps}</div>
              <div class="orb-sub">ГОТОВО</div>
            </button>
          </div>
          <button class="flank-btn" onclick="changeReps(1)" aria-label="Больше">+</button>
        </div>
      `}
      <button class="exercise-card" onclick="openGuide('${esc(cardStep.guide)}')">
        <span class="exercise-eyebrow">${cardEyebrow}</span>
        <h2 class="exercise-title">${esc(cardStep.name)}</h2>
        <p class="exercise-short">${esc(cardGuide.short || "")}</p>
        <span class="exercise-cta">Нажмите для подробной техники ›</span>
      </button>
    </div>
    ${ui.planOpen ? `
      <div class="overlay" onclick="togglePlan()">
        <div class="sheet" onclick="event.stopPropagation()">
          <div class="sheet-handle"></div>
          <div class="sheet-header">
            <div class="sheet-title">Этапы тренировки</div>
            <button class="close-btn" onclick="togglePlan()">✕</button>
          </div>
          ${w.steps.map((s, idx) => {
            const summary = s.kind === "timer" ? `${s.sets.length} × ${s.sets[0]} сек` : s.sets.join(" – ");
            return `
              <button class="plan-item ${idx === ui.stepIdx ? "active" : ""}" onclick="jumpToStep(${idx})">
                <div>
                  <div class="plan-item-title">${idx + 1}. ${esc(s.name)}</div>
                  <div class="plan-item-sub">${esc(s.block)} · ${esc(summary)}</div>
                </div>
                <span style="font-size:12px; color:${idx === ui.stepIdx ? "var(--accent)" : "var(--muted)"}; font-weight:600;">
                  ${idx === ui.stepIdx ? "Сейчас" : "Перейти ›"}
                </span>
              </button>
            `;
          }).join("")}
        </div>
      </div>
    ` : ""}
    ${ui.guideOpen ? `
      <div class="overlay" onclick="closeGuide()">
        <div class="sheet" onclick="event.stopPropagation()">
          <div class="sheet-handle"></div>
          <div class="sheet-header">
            <div>
              <div style="font-size:11px; color:var(--accent); font-weight:700; text-transform:uppercase;">${esc(modalStep.block)}</div>
              <div class="sheet-title">${esc(modalStep.name)}</div>
            </div>
            <button class="close-btn" onclick="closeGuide()">✕</button>
          </div>
          ${modalGuide.purpose ? `<div class="guide-block"><div class="guide-label">Назначение</div><p class="guide-text">${esc(modalGuide.purpose)}</p></div>` : ""}
          ${modalGuide.startPos ? `<div class="guide-block"><div class="guide-label">Исходное положение</div><p class="guide-text">${esc(modalGuide.startPos)}</p></div>` : ""}
          <div class="guide-block">
            <div class="guide-label">Техника по фазам</div>
            <ul class="guide-list">${(modalGuide.tech || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul>
          </div>
          <div class="guide-block"><div class="guide-label green">Что чувствовать</div><p class="guide-text">${esc(modalGuide.focus || "")}</p></div>
          <div class="guide-block"><div class="guide-label red">Частые ошибки</div><p class="guide-text">${esc(modalGuide.mistakes || "")}</p></div>
          ${modalGuide.control ? `<div class="guide-block"><div class="guide-label">Контроль и альтернатива</div><p class="guide-text">${esc(modalGuide.control)}${modalGuide.alt ? " • Альтернатива: " + esc(modalGuide.alt) : ""}</p></div>` : ""}
        </div>
      </div>
    ` : ""}
  `;
}

function renderPostWorkoutScreen() {
  const mainStep = ui.workout.steps.find((s) => s.isMain);
  const actual = mainStep ? (ui.doneByStep[mainStep.id] || []) : [];
  const total = actual.reduce((a, b) => a + b, 0);
  const activeZones = ui.zones;
  const extraZones = ui.extraZones;
  const painPills = [
    { val: 0, label: "Нет", cls: "sel-0" },
    { val: 1, label: "Едва", cls: "sel-1" },
    { val: 2, label: "Тянет", cls: "sel-2" },
    { val: 4, label: "Болит", cls: "sel-4" },
  ];
  const zoneRow = (z) => {
    const cur = ui.painMap[z.key] ?? 0;
    return `
      <div class="zone-row">
        <div class="zone-name"><span>${esc(z.label)}</span></div>
        <div class="pill-row">
          ${painPills.map((p) => `
            <button class="pain-pill ${cur === p.val ? p.cls : ""}" onclick="setZonePain('${z.key}', ${p.val})">${p.label}</button>
          `).join("")}
        </div>
      </div>
    `;
  };
  return `
    <div class="page-pad">
      <div style="font-size:12px; font-weight:700; color:var(--accent); text-transform:uppercase; letter-spacing:0.06em;">Тренировка завершена</div>
      <h1 style="font-size:24px; margin:4px 0 4px;">Итог: ${total} повт.</h1>
      <div style="font-size:13px; color:var(--muted); margin-bottom:20px;">${actual.length ? actual.join(" – ") : "Основная часть выполнена"}</div>
      <h2 class="section-title">Как дались подходы?</h2>
      <div class="effort-grid">
        ${EFFORT_OPTIONS.map((opt) => `
          <button class="effort-card ${ui.effortKey === opt.key ? "selected" : ""}" onclick="setEffort('${opt.key}')">
            <div class="effort-name">${opt.title}</div>
            <div class="effort-desc">${opt.desc}</div>
          </button>
        `).join("")}
      </div>
      <h2 class="section-title">Ощущения в суставах</h2>
      <div class="pain-box">
        ${activeZones.length === 0 && !ui.showNoPainExpanded ? `
          <div style="display:flex; align-items:center; justify-content:space-between; gap:10px;">
            <span style="font-size:14px; color:var(--green); font-weight:600;">✓ Суставы не беспокоили</span>
            <button class="mini-pill" onclick="ui.showNoPainExpanded = true; render();">Отметить дискомфорт</button>
          </div>
        ` : `
          ${activeZones.map(zoneRow).join("")}
          ${(ui.showExtraZones || ui.showNoPainExpanded) ? extraZones.map(zoneRow).join("") : extraZones.length ? `
            <button class="text-link-btn" onclick="ui.showExtraZones = true; render();">+ добавить другой</button>
          ` : ""}
        `}
      </div>
      <div class="chips-row">
        <button class="toggle-chip ${ui.painWorsened ? "active" : ""}" onclick="ui.painWorsened = !ui.painWorsened; render();">
          Боль усиливалась от подхода к подходу
        </button>
        <button class="toggle-chip ${ui.ctxPullups ? "active" : ""}" onclick="ui.ctxPullups = !ui.ctxPullups; render();">
          Сегодня были тяжёлые подтягивания
        </button>
        <button class="toggle-chip ${ui.ctxAbs ? "active" : ""}" onclick="ui.ctxAbs = !ui.ctxAbs; render();">
          Сегодня был тяжёлый пресс
        </button>
      </div>
      <p class="gate-error">${esc(ui.gateError)}</p>
      <button class="primary-cta" style="margin-top:auto;" onclick="saveWorkoutResult()">Сохранить</button>
    </div>
  `;
}

function renderSummaryScreen() {
  const s = ui.summary;
  return `
    <div class="page-pad" style="justify-content:center;">
      <div style="width:58px; height:58px; border-radius:50%; background:rgba(52,199,89,0.18); color:var(--green); display:flex; align-items:center; justify-content:center; margin-bottom:16px; font-size:26px;">✓</div>
      <h1 style="font-size:26px; margin:0 0 8px;">${esc(s.headline)}</h1>
      <p style="font-size:14.5px; color:var(--muted); line-height:1.5; margin:0 0 22px;">${esc(s.message)}</p>
      <div class="pain-box" style="margin-bottom:24px;">
        <div style="font-size:12px; color:var(--muted); margin-bottom:4px;">Выполнено сегодня</div>
        <div style="font-size:20px; font-weight:700; margin-bottom:12px;">${s.actualTotal} повторений</div>
        <div style="font-size:12px; color:var(--muted); margin-bottom:4px;">Следующая тренировка</div>
        <div style="font-size:15px; font-weight:600; color:var(--accent);">${esc(s.nextWorkoutLabel)}</div>
      </div>
      <button class="secondary-cta" onclick="copyTrainerReport()">Скопировать JSON-отчёт для тренера</button>
      <button class="primary-cta" onclick="loadCurrent()">Готово</button>
    </div>
  `;
}

function renderSettingsModal() {
  return `
    <div class="overlay" onclick="closeSettings()">
      <div class="sheet" onclick="event.stopPropagation()">
        <div class="sheet-handle"></div>
        <div class="sheet-header">
          <div class="sheet-title">Настройки</div>
          <button class="close-btn" onclick="closeSettings()">✕</button>
        </div>
        <div class="setting-row" onclick="toggleSound()">
          <span style="font-size:14px; font-weight:600;">Звук таймера</span>
          <div class="switch ${soundOn ? "on" : ""}"></div>
        </div>
        <button class="secondary-cta" style="margin-bottom:16px;" onclick="testAllSignals()">
          ${esc(ui.testSignalLabel || "🔊 Проверить сигналы таймера")}
        </button>
        <button class="secondary-cta" onclick="copyTrainerReport()">📋 Скопировать JSON-отчёт тренеру</button>
      </div>
    </div>
  `;
}

function changeReps(delta) {
  unlockAudio();
  ui.inputReps = Math.max(0, (ui.inputReps || 0) + delta);
  haptic("light");
  persistSession();
  render();
}

function openGuide(guideKey) {
  unlockAudio();
  ui.guideKeyOverride = guideKey || null;
  ui.guideOpen = true;
  render();
}

function closeGuide() {
  ui.guideOpen = false;
  ui.guideKeyOverride = null;
  render();
}

function togglePlan() {
  unlockAudio();
  ui.planOpen = !ui.planOpen;
  render();
}

function jumpToStep(idx) {
  unlockAudio();
  clearTimer();
  ui.stepIdx = idx;
  ui.setIdx = 0;
  ui.planOpen = false;
  prepareCurrentSet();
  haptic("light");
  persistSession();
  render();
}

function openSettings() {
  unlockAudio();
  ui.settingsOpen = true;
  render();
}

function closeSettings() {
  ui.settingsOpen = false;
  render();
}

function toggleSound() {
  soundOn = !soundOn;
  localStorage.setItem(SOUND_KEY, soundOn ? "1" : "0");
  render();
}

function setEffort(key) {
  ui.effortKey = key;
  haptic("light");
  render();
}

function setZonePain(zone, val) {
  ui.painMap[zone] = val;
  haptic("light");
  render();
}

function pickOnboard(field, value, advance) {
  draft[field] = value;
  haptic("light");
  if (advance) ui.onboardStep += 1;
  render();
}

function toggleList(field, id) {
  const list = draft[field];
  const idx = list.indexOf(id);
  if (idx === -1) list.push(id);
  else list.splice(idx, 1);
  haptic("light");
  render();
}

function nextOnboard() {
  ui.onboardStep += 1;
  render();
}

async function submitPassword() {
  const input = document.getElementById("password");
  const password = input ? input.value : "";
  ui.gateError = "";
  try {
    me = await api("/api/auth/unlock", { method: "POST", body: JSON.stringify({ password }) });
    if (!me.has_profile) {
      ui.screen = "onboarding";
      ui.onboardStep = 0;
      render();
      return;
    }
    await loadCurrent();
  } catch (error) {
    if (error.status === 429) ui.gateError = "Слишком много попыток. Подождите 15 минут.";
    else if (error.status === 403) ui.gateError = "Нужен пароль.";
    else if (error.status === 401) ui.gateError = "Неверный пароль.";
    else ui.gateError = "Не удалось войти.";
    render();
  }
}

async function submitOnboarding() {
  ui.gateError = "";
  try {
    const payload = await api("/api/onboarding", {
      method: "POST",
      body: JSON.stringify({
        baseline_1set_max: draft.baseline_1set_max,
        goal_1set_max: draft.goal_1set_max,
        sessions_per_week: draft.sessions_per_week,
        equipment: draft.equipment,
        joints: draft.joints,
        fatigued: draft.fatigued,
        pain_score: draft.pain_score,
      }),
    });
    clearDraft();
    applyPayload(payload, false);
    render();
  } catch (error) {
    ui.gateError = "Не получилось сохранить анкету.";
    render();
  }
}

async function loadCurrent() {
  clearTimer();
  ui.settingsOpen = false;
  ui.screen = "loading";
  render();
  const payload = await api("/api/workout/current");
  applyPayload(payload, false);
  render();
}

async function saveWorkoutResult() {
  ui.gateError = "";
  const mainStep = ui.workout.steps.find((s) => s.isMain);
  const actual = mainStep ? (ui.doneByStep[mainStep.id] || []).filter((n) => typeof n === "number") : [];
  try {
    const outcome = await api("/api/workout/complete", {
      method: "POST",
      body: JSON.stringify({
        effort: ui.effortKey,
        actual_sets: actual,
        pain_by_zone: ui.painMap,
        pain_increased: ui.painWorsened,
        pullups: ui.ctxPullups,
        abs: ui.ctxAbs,
      }),
    });
    clearDraft();
    ui.summary = {
      headline: outcome.headline,
      message: outcome.message,
      nextWorkoutLabel: outcome.next_workout_label,
      actualTotal: outcome.actual_total,
      restHours: outcome.rest_hours,
    };
    ui.screen = "summary";
    haptic("success");
    render();
  } catch (error) {
    ui.gateError = "Не удалось сохранить тренировку.";
    render();
  }
}

async function handleMorningCheck(stiff) {
  try {
    await api("/api/checkin/morning", {
      method: "POST",
      body: JSON.stringify({ pain_score: 0, stiffness_worse: stiff, affected_joints: [] }),
    });
    const fresh = await api("/api/workout/current");
    applyPayload(fresh, true);
    showToast(stiff ? "Отдых продлён до 72 ч — бережём сустав" : "Отлично, восстановление по плану");
    render();
  } catch (e) {
    showToast("Не удалось отправить чек-ин");
  }
}

async function clearMedicalPause() {
  try {
    await api("/api/checkin/morning", {
      method: "POST",
      body: JSON.stringify({ pain_score: 0, stiffness_worse: false, affected_joints: [] }),
    });
    clearDraft();
    await loadCurrent();
    showToast("Возвращаемся через лёгкую разгрузку");
  } catch (e) {
    showToast("Не удалось снять паузу");
  }
}

async function copyTrainerReport() {
  try {
    const report = await api("/api/profile/export");
    const text = JSON.stringify(report, null, 2);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    showToast("JSON-отчёт скопирован");
  } catch (e) {
    showToast("Не удалось скопировать");
  }
}

async function bootstrap() {
  initTelegram();
  try {
    me = await api("/api/me");
  } catch (error) {
    ui.screen = "password";
    ui.gateError = error.status === 401 ? "Откройте приложение из Telegram." : "Нет связи с сервером.";
    render();
    return;
  }
  if (!me.is_authorized) {
    ui.screen = "password";
    render();
    return;
  }
  if (!me.has_profile) {
    ui.screen = "onboarding";
    render();
    return;
  }
  try {
    await loadCurrent();
  } catch (e) {
    ui.gateError = "Не удалось загрузить тренировку.";
    ui.screen = "password";
    render();
  }
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", bootstrap);
else bootstrap();
