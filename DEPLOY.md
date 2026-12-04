# Деплой

Сборка и тесты идут в GitHub Actions. На VPS нет `docker build` и нет `uv`: только `.env`, pull образа и `docker compose -f compose.prod.yaml up`.

Каталог из секрета `VPS_APP_DIR` нужно создать до первого деплоя и положить туда `.env`. Workflow копирует только `compose.prod.yaml` и `Caddyfile`.

## `.env` на VPS

```env
IMAGE_NAME=ghcr.io/owner/repo
APP_DOMAIN=pushup.example.com
POSTGRES_USER=pushup
POSTGRES_PASSWORD=change-me
POSTGRES_DB=pushup
DATABASE_URL=postgresql+asyncpg://pushup:change-me@postgres:5432/pushup
BOT_TOKEN=123456:telegram-bot-token
APP_ACCESS_PASSWORD=change-me
MINI_APP_URL=https://pushup.example.com
DEBUG=false
```

`IMAGE_NAME` — нижний регистр, тот же адрес, куда Actions пушит образ: `ghcr.io/<owner>/<repo>`. `MINI_APP_URL` должен начинаться с `https://`, иначе бот пришлёт ссылку текстом и не поставит кнопку WebApp. `APP_DOMAIN` — только хост, без схемы. DNS этого хоста смотрит на VPS, порты 80 и 443 открыты. `BOT_TOKEN` пустым не оставлять: процесс бота сразу выходит, а `restart: unless-stopped` поднимает его снова.

Пароль в `DATABASE_URL` совпадает с `POSTGRES_PASSWORD`. Пользователь в URL совпадает с `POSTGRES_USER`. Без строки `POSTGRES_PASSWORD` контейнер Postgres сразу выходит, `depends_on: service_healthy` ждёт его до таймаута SSH, и job падает через 10 минут без текста ошибки.

## GitHub Secrets

| Secret | Что положить |
| --- | --- |
| `VPS_HOST` | IP или хост VPS |
| `VPS_USER` | SSH-пользователь, он в группе `docker` |
| `VPS_SSH_KEY` | приватный ключ целиком; публичная часть уже в `authorized_keys` |
| `VPS_APP_DIR` | абсолютный путь каталога с `.env` |
| `GHCR_TOKEN` | PAT с `read:packages` на этот образ |
| `APP_DOMAIN` | тот же хост, что `APP_DOMAIN` в `.env` |

Пакет в ghcr.io после первого пуша приватный. `GHCR_TOKEN` должен иметь к нему доступ на pull. Actions публикует образ своим `GITHUB_TOKEN`, отдельный секрет для push не нужен.
