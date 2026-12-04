# Pushup 100 — шаги реализации

Чеклист сборки Mini App: FastAPI + Decision Engine + PostgreSQL + Telegram-бот + HTTPS.

Статусы: `[ ]` не сделано, `[x]` сделано.

---

## Шаг 1. Каркас проекта, uv, Docker Compose и `/health`

- [x] Структура проекта на Python 3.12 с uv:

```text
app/
├── main.py          # FastAPI app, раздача static, /health
├── config.py        # pydantic-settings (.env)
├── domain/          # Decision Engine, онбординг, упражнения
├── db/              # engine, models, repositories, alembic
├── api/             # роутеры FastAPI + Telegram auth
├── bot/             # aiogram 3 + APScheduler
└── static/          # index.html, styles.css, app.js
tests/
```

- [x] `pyproject.toml`
- [x] `.env.example`
- [x] Multi-stage `Dockerfile` на базе uv, non-root пользователь
- [x] Локальный `docker-compose.yml`: `api`, `postgres:16-alpine` с healthcheck
- [x] `GET /health` с реальной проверкой БД (`SELECT 1`)
- [x] Базовый тест `/health`

### Проверка

- [x] `docker compose up --build` стартует чисто
- [x] `http://localhost:8000/health` → `{"status": "ok", "db": "ok"}`
- [x] `uv run ruff check .` зелёный
- [x] `uv run pytest` зелёный

---

## Шаг 2. Decision Engine и калибратор онбординга (`app/domain/`)

Источник логики: `docs/reference_prototype.html`. Чистый типизированный Python, без зависимостей от БД и HTTP.

- [x] `app/domain/exercises.py` — все упражнения, краткие подсказки для главного экрана и полная биомеханика (назначение, исходное положение, фазы, ощущения, ошибки, контроль, альтернативы)
- [x] `app/domain/onboarding.py` — калибратор анкеты:
  - базовый максимум за 1 подход
  - цель
  - частота в неделю
  - инвентарь
  - проблемные суставы + балл боли
  - усталость / серии без разгрузки
  - сопутствующие нагрузки
  - генерирует стартовый профиль и состояние (`DELOAD` при усталости или боли, иначе старт `A → B → C`)
- [x] `app/domain/engine.py` — генератор текущей тренировки (этапы, подходы, таймеры отдыха, ориентировочное время в минутах)
- [x] Обработчик завершения сессии и утреннего чек-ина

### Правила

- [x] `RULE_0A_RED_STOP`: `pain_score >= 4` или нарастание боли в подходах или усиление наутро → `MEDICAL_PAUSE` до `pain_score <= 1`
- [x] `RULE_0B_YELLOW_JOINT`: `1 <= pain_score <= 3` → `min_target_rir = 2`; День B только с резинкой до 2 недель подряд с `pain_score == 0`; потолок Дня C `0.70 × M`; шаг прогрессии `+3–4%`; сдвиг паузы `48ч → 72ч` при утренней скованности
- [x] `RULE_CONCURRENT_GUARD`: пресс/подтягивания в тот же день или накануне при боли в локте `>= 2`
- [x] Внутренний маппинг 4 уровней тяжести (Легко / Комфортно / Тяжело, но чисто / На пределе) в расчётные RPE/RIR
- [x] Расчёт `next_workout_at` и `morning_checkin_due_at` в UTC с учётом часового пояса пользователя
- [x] Unit-тесты в `tests/test_domain.py`: все правила, переходы `DELOAD → A → B → C`, онбординг

### Проверка

- [x] `pytest` по домену зелёный
- [x] Ни одно правило тренера из прототипа не потеряно

---

## Шаг 3. База данных (PostgreSQL + SQLAlchemy 2.0 + Alembic)

- [x] Асинхронные модели SQLAlchemy 2.0 в `app/db/models.py`
- [x] Слой репозиториев
- [x] Первая миграция Alembic
- [x] `alembic/env.py` на asyncpg и `app.config.settings`

### Таблицы

- [x] `users`: `id`, `telegram_id` (BigInteger, unique, index), `username`, `first_name`, `is_authorized` (bool, default False), `timezone` (str, default `"Asia/Irkutsk"` или `"Europe/Moscow"`), `notifications_enabled` (bool, default True), `created_at`
- [x] `athlete_profiles`: `user_id` (FK unique), `profile_data` (JSONB), `state_data` (JSONB), `next_workout_at` (DateTime TZ), `last_notified_workout_at` (DateTime TZ, nullable), `morning_checkin_due_at` (DateTime TZ, nullable), `morning_checkin_notified_at` (DateTime TZ, nullable), `updated_at`
- [x] `workout_sessions`: `id`, `user_id` (FK), `completed_at`, `mode`, `microcycle_day`, `planned_sets` (JSONB), `actual_sets` (JSONB), `difficulty_level`, `pain_score`, `pain_increased`, `pain_joints` (JSONB), `concurrent_flags` (JSONB), `engine_decisions` (JSONB)
- [x] `morning_checkins`: `id`, `user_id` (FK), `session_id` (FK nullable), `created_at`, `pain_score`, `stiffness_worse`, `affected_joints` (JSONB)
- [x] Тесты репозитория

### Проверка

- [x] `uv run alembic upgrade head` чисто накатывается на пустую БД
- [x] Интеграционные тесты проходят

---

## Шаг 4. Авторизация (initData + пароль входа) и REST API

### `app/api/auth.py`

- [x] Валидация заголовка `X-Telegram-Init-Data` по схеме Telegram WebApp (HMAC-SHA256 с `BOT_TOKEN`, свежесть `auth_date <= 24h`)
- [x] Dev-режим `DEBUG_DEV_TELEGRAM_ID` только при `DEBUG=true` (в проде выключен)
- [x] Dependency `get_authorized_user`: только `is_authorized=True`, иначе `403 {"detail": "password_required"}`

### Эндпоинты

- [x] `GET /api/me` — `is_authorized`, `has_profile`, уведомления, часовой пояс
- [x] `POST /api/auth/unlock` — сверка password с `settings.APP_ACCESS_PASSWORD` через `secrets.compare_digest`; rate limit 5 неверных попыток на `telegram_id` за 15 минут (иначе 429); при успехе `users.is_authorized = True`
- [x] `POST /api/onboarding` — сохраняет откалиброванный профиль, возвращает первую тренировку
- [x] `GET /api/workout/current` — текущая тренировка, этапы, время, статус утреннего чек-ина и медпаузы
- [x] `POST /api/workout/complete` — лог, Decision Engine, обновление `next_workout_at`, понятный итог
- [x] `POST /api/checkin/morning` — утренний чек-ин с пересчётом паузы/режима
- [x] `PATCH /api/me/settings` — уведомления и часовой пояс
- [x] `GET /api/history` и `GET /api/profile/export` — история сессий и экспорт JSON

### Тесты (`httpx.AsyncClient`)

- [x] Невалидный initData → 401
- [x] Закрытый доступ без пароля → 403
- [x] Rate limit при брутфорсе → 429
- [x] Успешный unlock
- [x] Онбординг
- [x] Завершение тренировки
- [x] Утренний чек-ин

### Проверка

- [x] Все API-тесты зелёные
- [x] Закрытые эндпоинты отдают 401/403 без валидной подписи и пароля

---

## Шаг 5. UI прототипа + экраны пароля и онбординга

Перенос `docs/reference_prototype.html` → `app/static/` (`index.html`, `styles.css`, `app.js`). Профиль и история — REST API. Незавершённые подходы текущей сессии — `localStorage`.

### UX 1-в-1

- [ ] Тёмная тема, крупный оранжевый круг «ГОТОВО», кнопки − / +, строка подходов сверху, СДЕЛАНО / ВСЕГО, пилюля `⏱ ~XX мин` в шапке
- [ ] Автостарт таймера отдыха после «ГОТОВО», SVG-кольцо прогресса
- [ ] 3 WebAudio-сигнала (середина, последние 5 сек, финиш) и проверка звуков в настройках
- [ ] Крупное название упражнения + краткое описание под оранжевой кнопкой; клик открывает полную технику
- [ ] Кнопка ☰ в шапке открывает план этапов
- [ ] Экран после тренировки: 4 карточки тяжести без RPE/RIR, только активные проблемные суставы (+ кнопка «добавить другой»), флаг нарастания боли

### Новые экраны

- [ ] Пароль (`is_authorized === false`): поле пароля, оранжевая кнопка «Войти», обработка 403/429
- [ ] Онбординг (`has_profile === false`): 5 экранов с крупными кнопками (1-set max, цель, частота/неделя, инвентарь, проблемные суставы и усталость)

### Проверка (`DEBUG=true`, `http://localhost:8000`)

- [ ] Пароль → анкета → тренировка с таймером и звуком
- [ ] F5: прогресс подгружается из PostgreSQL
- [ ] Ошибок в консоли нет

---

## Шаг 6. Telegram-бот (aiogram 3) и пуш-уведомления

Точка входа: `python -m app.bot.runner`. Отдельный сервис `bot` в `docker-compose.yml` на том же образе, что и `api`.

- [ ] `/start` — приветствие + кнопка `WebAppInfo(url=settings.MINI_APP_URL)` «Открыть тренировку»
- [ ] `/notifications` — inline-кнопки вкл/выкл пушей и выбор часового пояса
- [ ] APScheduler раз в 5 минут:
  - авторизованные с `notifications_enabled=True`, `next_workout_at <= now()` и пуш ещё не отправлен (`last_notified_workout_at < next_workout_at` или NULL) → уведомление с названием сессии и кнопкой «Начать», затем `last_notified_workout_at`
  - `morning_checkin_due_at <= now()` (боль или жёлтая/красная зона) → короткий пуш про утренний чек-ин
- [ ] `TelegramForbiddenError`: бот заблокирован → `notifications_enabled=False`, работа продолжается
- [ ] Unit-тесты выборки и защиты от дублей пушей с моком Bot API

### Проверка

- [ ] Бот отвечает на `/start` в Telegram
- [ ] При `next_workout_at = NOW()` в локальной БД приходит ровно один пуш с кнопкой запуска

---

## Шаг 7. Продакшен-инфраструктура и CI/CD (слабый VPS)

Минимум RAM и диска на VPS. Сборка образа и тесты — только в GitHub Actions. На сервере нет `build:` и нет `uv`: только pull готового образа и `up`.

### Dockerfile

- [ ] Multi-stage, финальный образ `python:3.12-slim`, процесс от non-root пользователя
- [ ] Зависимости: `uv sync --locked --no-dev` с `--mount=type=cache,target=/root/.cache/uv`

### `Caddyfile`

```caddyfile
{$APP_DOMAIN} {
    reverse_proxy api:8000
}
```

### `compose.prod.yaml`

`name: pushup-100`. Секций `build:` нет — только готовый `image: ${IMAGE_NAME}:latest`.

Общий YAML-якорь `x-app`:

- `env_file: .env`
- `restart: unless-stopped`
- `depends_on: postgres: condition: service_healthy`

Сервисы:

- [ ] `caddy` — `caddy:2-alpine`, порты `80:80` и `443:443`, `./Caddyfile:/etc/caddy/Caddyfile:ro`, volumes `caddy_data` и `caddy_config`, `mem_limit: 128m`
- [ ] `api` — якорь `x-app`, `command: ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]`, порты наружу не публикуются, `mem_limit: 256m`
- [ ] `bot` — якорь `x-app`, `command: ["python", "-m", "app.bot.runner"]`, `mem_limit: 192m`
- [ ] `postgres` — `postgres:16-alpine`, `command: ["postgres", "-c", "shared_buffers=64MB", "-c", "work_mem=4MB", "-c", "max_connections=25"]`, `shm_size: 128mb`, volume `pg_data`, healthcheck через `pg_isready`, `mem_limit: 256m`

### `.github/workflows/ci-cd.yml`

- [ ] `test` (push и pull_request в `main`): сервисный контейнер `postgres:16-alpine` → `uv sync --frozen` → `uv run ruff check .` → `uv run pytest`
- [ ] `build` (только push в `main`, `needs: test`):
  - `docker/setup-buildx-action`
  - `docker/login-action` в `ghcr.io` через `GITHUB_TOKEN`
  - `docker/build-push-action`, `platforms: linux/amd64`, кэш `type=gha`, пуш в `ghcr.io` с тегами `latest` и `sha-<short>`
- [ ] `deploy` (`needs: build`):
  - `appleboy/scp-action`: `compose.prod.yaml` и `Caddyfile` → `${{ secrets.VPS_APP_DIR }}`
  - `appleboy/ssh-action`: `cd ${{ secrets.VPS_APP_DIR }}` → `docker login ghcr.io` → `docker compose -f compose.prod.yaml pull` → `docker compose -f compose.prod.yaml run --rm api alembic upgrade head` → `docker compose -f compose.prod.yaml up -d --remove-orphans` → `curl -fsS https://$APP_DOMAIN/health` → `docker image prune -af`

### `DEPLOY.md`

- [ ] Шаблон продакшен-`.env` на VPS
- [ ] GitHub Secrets: `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`, `VPS_APP_DIR`, `GHCR_TOKEN`, `APP_DOMAIN`
