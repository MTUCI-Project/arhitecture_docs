# Развёртывание и конфигурация

Репозитории не имеют единого root-compose: каждый проект поднимает свою часть инфраструктуры. В рабочей директории есть два compose-файла: `control-plane/docker-compose.dev.yml` (инфраструктура backend) и `radio-engine/docker-compose.yml` / `docker-compose.prod.yml` (движок + его инфраструктура). `web-frontend` и Flutter не содержат Docker/nginx/CI конфигов.

## 1. Dev-топология

```mermaid
flowchart TB
    DEVWEB[web-frontend :5173\nVite dev server]
    DEVAPI[control-plane :3000\ntsx watch + /docs]
    DEVRE[radio-engine :8080\nHTTP API + метрики]
    DEVICE[Icecast :8000]
    DEVPG[(PostgreSQL :5432\nadmin/admin123/db)]
    DEVRED[(Redis :6379\nAOF)]
    DEVMIN[(MinIO :9000/:9001)]
    ADMIN[Adminer :8080]
    RI[RedisInsight :8001]

    DEVWEB -->|REST + WS; CORS whitelist| DEVAPI
    DEVAPI --> DEVPG
    DEVAPI --> DEVRED
    DEVAPI --> DEVMIN
    DEVAPI -->|RADIO_ENGINE_URL| DEVRE
    DEVRE --> DEVRED
    DEVRE --> DEVMIN
    DEVRE -->|source PUT| DEVICE
    DEVICE --> LIST[Слушатели]
    ADMIN --> DEVPG
    RI --> DEVRED
```

Порядок_dev-старта (`control-plane/README.md:5-29`): `npm install` → `docker compose -f docker-compose.dev.yml up -d` → `prisma:generate` → `prisma:migrate` → `prisma:seed` → `npm run dev`. Движок поднимается отдельно: `docker compose up` в `radio-engine`.

`control-plane/docker-compose.dev.yml`: MinIO (9000/9001, volume `./data/minio`), `postgres:15` (5432, volume `./data/postgres`), `adminer` (8080), `redis:7-alpine` (6379, AOF, healthcheck), `redis/redisinsight` (8001). `start-docker.sh` — обёртка над `docker compose up -d`.

`radio-engine/docker-compose.yml`: `icecast`, `minio`, `redis`, `radio`; порты 8000/9000/9001/6379/8080; `env_file: .env`; volume `radio-cache:/var/cache/radio-engine` и `minio-data:/data`; `restart: unless-stopped`; healthcheck’ов и bucket-init нет.

⚠️ Два стека поднимают собственные экземпляры Redis/MinIO на одних и тех же портах — при одновременном запуске возможен конфликт. Необходимо либо использовать общий инстанс, либо развести порты и синхронизировать env (`MINIO_BUCKET` backend = `oncast-media`, движок ищет `music/alerts/archive`).

## 2. Prod-топология движка

```mermaid
flowchart TB
    INET[Интернет] -->|80| NG[nginx:1.27-alpine\nDOMAIN / client_max_body_size 32m\nproxy_pass http://radio:8080]
    NG --> RAD[radio\nGo binary + ffmpeg\nhealth /health/ready]
    MI[minio-init\nmc: create music/alerts/archive\nrestart: no] --> RAD
    MS3[minio] --> MI
    RD[redis:7-alpine] --> RAD
    IC[icecast\nвнутренняя сеть] --> RAD
    RAD -->|/metrics| PROM[Prometheus scrap]
    IC -.->|"НЕТ маршрута в prod compose!\nнужен отдельный ingress :8000"| LIST[Слушатели]
```

`radio-engine/docker-compose.prod.yml`:

- `minio-init` (`minio/mc`, `restart: "no"`) монтирует `deploy/minio-init.sh`, ждёт healthcheck MinIO и создаёт бакеты `music`, `alerts`, `archive`.
- `radio` зависит от `icecast: service_started`, `minio-init: service_completed_successfully`, `redis: service_healthy`; healthcheck `wget -qO- /health/ready | grep '"ready":true'`, 18 попыток.
- nginx — единственный сервис с `ports: "80:80"`; зависит от `radio: service_healthy`; `deploy/nginx.conf.template`: HTTP/1.1, `X-Real-IP`/`X-Forwarded-*`, `proxy_read_timeout/send_timeout 60s`, `proxy_buffering off`.
- Dockerfile: multi-stage `golang:1.25-alpine` → `alpine:3.22` + `ffmpeg`, `ca-certificates`; binary `/usr/local/bin/radio`, каталог `/var/cache/radio-engine`; HEALTHCHECK/EXPOSE не объявлены.

## 3. Prod-топология control-plane и клиентов

```mermaid
flowchart LR
    BROWSER[Браузер] -->|static + SPA fallback| STATIC[(Static hosting\ndist/)]
    BROWSER -->|"REST /auth, /stations, ...\nWS /ws/..."| API[control-plane\nnode dist/server.js :3000]
    API --> PG[(PostgreSQL)]
    API --> RD[(Redis)]
    API --> S3[(MinIO)]
    API -->|RADIO_ENGINE_URL| RAD[radio-engine]
    RAD --> IC[(Icecast)]
```

- `control-plane`: `npm run build` → `node dist/server.js`; Swagger `/docs` отключён в production; cookies `secure=true`; CORS **захардкожен** на `http://localhost:5173`, `trust proxy` закомментирован — за reverse proxy потребуется правка и включение `trust proxy` для корректных IP-лимитов.
- Нет Dockerfile, k8s-манифестов, production-compose и отдельной prod-миграции (`prisma:migrate` = `prisma migrate dev`).
- `web-frontend`: `npm ci && npm run build && npm run preview` (4173); для прода — статика `dist/` с SPA fallback на `index.html` для `/stations/:id`, `/listen/:slug` и т.д. `VITE_API_URL`/`VITE_WS_URL` вшиваются в сборку; Vite-прокси нет — нужен CORS и корректный `SameSite`.
- Flutter: стандартные сборки для Android/iOS/macOS/Windows/Linux; web шаблон функционально ограничен. Не зависит от серверной инфраструктуры.

## 4. Матрица конфигурации

### control-plane (`src/config/env.ts`, zod-валидация, `process.exit(1)` при ошибке)

| Группа | Переменные |
|---|---|
| Приложение | `NODE_ENV`, `PORT=3000`, `LOG_LEVEL=info` |
| Логи | `LOG_TO_FILE` (схема default `true`, `.env.example` — `false`), `LOG_DIR=./logs`, `LOG_APP_FILE_BASENAME=app.log`, `LOG_ACCESS_FILE_BASENAME=access.log`, `LOG_ERROR_FILE_BASENAME=error.log`, `LOG_ROTATE_INTERVAL=1d`, `LOG_ROTATE_SIZE=50M`, `LOG_MAX_FILES=14` |
| PostgreSQL | `DATABASE_URL` (обязательна) |
| Redis | `REDIS_HOST`, `REDIS_PORT`, `ENGINE_EVENTS_STREAM=radio.events`, `TTS_REQUESTS_STREAM=tts.requests`, `TTS_EVENTS_STREAM=tts.events`, `STREAM_CONSUMER_NAME` (не используется) |
| MinIO | `MINIO_ENDPOINT`, `MINIO_PORT`, `MINIO_USE_SSL=false`, `MINIO_ACCESS_KEY/SECRET_KEY`, `MINIO_BUCKET=oncast-media`, `MINIO_PRESIGN_EXPIRES=3600` (не используется), `MAX_UPLOAD_BYTES=104857600`, `MAX_AUDIO_DURATION_SEC=21600` |
| Движок | `RADIO_ENGINE_URL=http://127.0.0.1:8080`, `RADIO_ENGINE_TOKEN`, `PUBLIC_STREAM_BASE_URL=http://localhost:8000`, `STATION_LIMIT_PER_USER=10` |
| JWT | `JWT_SECRET` ≥32, `JWT_EXPIRES_IN=900`, `JWT_REFRESH_SECRET` ≥32, `JWT_REFRESH_EXPIRES_IN=2592000` |
| Seed | `SEED_DEV_USERS`, `SEED_ADMIN_EMAIL/PASSWORD`, `SEED_USER_EMAIL/PASSWORD`, `SEED_DELETED_EMAIL/PASSWORD` |

### radio-engine (`internal/config/config.go`, `.env.example`)

| Группа | Переменные (default) |
|---|---|
| HTTP | `HTTP_ADDR=:8080`, `HTTP_BEARER_TOKEN=""` (пусто = без авторизации), `SHUTDOWN_TIMEOUT_SECONDS=15` (HTTP-сервер использует фиксированные 5 с) |
| Инстанс | `INSTANCE_ID=hostname`, `MAX_STATIONS=20` |
| FFmpeg | `FFMPEG_PATH=ffmpeg`, `FFPROBE_PATH=ffprobe` (не используется) |
| Icecast | `ICECAST_URL=http://127.0.0.1:8000`, `ICECAST_SOURCE_USER=source`, `ICECAST_SOURCE_PASSWORD=hackme`, `STATION_DESCRIPTION`, `STATION_GENRE` |
| MinIO | `MINIO_ENDPOINT=127.0.0.1:9000`, `MINIO_ACCESS_KEY/SECRET_KEY=minioadmin`, `MINIO_SECURE=false`, `MINIO_REGION=""`, `MINIO_TIMEOUT_SECONDS=15`, `MINIO_RETRIES=3` |
| Кеш | `MEDIA_CACHE_DIR=/tmp/radio-engine-cache`, `MEDIA_CACHE_MAX_BYTES=5368709120` |
| Redis | `REDIS_ADDR=127.0.0.1:6379`, `REDIS_PASSWORD=""`, `REDIS_DB=0`, `REDIS_STREAM=radio.events`, `REDIS_TIMEOUT_SECONDS=3` |
| Deploy-only | `MINIO_ROOT_USER/PASSWORD`, `ICECAST_ADMIN_PASSWORD`, `ICECAST_RELAY_PASSWORD`, `ICECAST_HOSTNAME`, `DOMAIN` |

⚠️ `.env` движка с dev-секретами (`admin/admin123`, `hackme`) отслеживается git'ом, хотя указан в `.gitignore`. Перед продакшеном — заменить все секреты и исключить файл из репозитория.

### web-frontend

`VITE_API_URL=http://localhost:3000`, `VITE_WS_URL=ws://localhost:3000`, `VITE_APP_NAME=Oncast` (не используется). Инъекция через `loadEnv(..., '')` + `define` → `__ONCAST_API_URL__`, `__ONCAST_WS_URL__`. В тексте ошибки `api-error.ts:97` указан несуществующий `VITE_ONCAST_API_URL` — naming поддерживается вручную.

## 5. Масштабирование и отказоустойчивость

- **Горизонтальное масштабирование движка**: несколько реплик `radio-engine`, каждая с лимитом `MAX_STATIONS` (20). Выбор станции делает control-plane; после рестарта реплики backend заново вызывает `upsertStation → refillQueue → play` для `desiredState=on_air`.
- **Устойчивость к рестарту движка**: станции и очереди не хранятся в БД движка — восстанавливаются из control-plane. Redis Stream сохраняет события, но consumer в backend начинает с `0-0` и полагается на `eventId`.
- **Устойчивость к рестарту backend**: consumer'ы читают stream заново, дедупликация по `EngineEvent.eventId`; TTS-job'ы возобновляются по статусу из БД.
- **Graceful shutdown**: движок — `signal.NotifyContext` → HTTP (5 с) → stopAll (15 с) → dispatcher; backend — stop consumers/WS → `server.close()` → `prisma.$disconnect()`, `redis.disconnect()`, forced exit через 10 с.
- **Readiness движка** проверяет MinIO, Redis и `capacity < max`, но **не проверяет Icecast**; при заполнении capacity сервис становится `ready:false`.

## 6. Наблюдаемость

| Компонент | Механизм |
|---|---|
| radio-engine | JSON-логи `slog` в stdout; request/correlation ID; Prometheus `/metrics` (`stations`, `event_backlog`, `media_failures_total`, `track_events_total`, `announcement_events_total`, `icecast_reconnects_total`, `audio_underruns_total`, `ffmpeg_processes`) |
| control-plane | pino/pino-http, app/access/error logs с ротацией gzip и redaction авторизации/cookies; requestId, userId в customProps; `/health`, `/db/ping`, `/storage/ping`, `/redis/ping` |
| web-frontend | sonner-toasts, `unhandledrejection`, `oncast:session-expired`; нет telemetry/APM |
| Flutter | нет логирования/телеметрии |

Ограничение: метрика `event_backlog` обновляется только при вызове `/health/ready`, `audio_underruns_total` нигде не инкрементируется.

## 7. Безопасность конфигурации (что проверить перед продом)

1. Заменить dev-секреты PostgreSQL/MinIO/Icecast; удалить отслеживаемый `radio-engine/.env`.
2. Убрать Bearer-fallback control-plane в production ужесточением кода (сейчас он зависит от `NODE_ENV !== 'production'`).
3. Перейти с CORS `http://localhost:5173` на реальный домен и включить `trust proxy`.
4. Настроить ingress для Icecast `:8000` (иначе слушатели не получат эфир).
5. Зафиксировать теги образов `moul/icecast`, `minio/minio`, `minio/mc`.
6. Добавить production-миграции и Dockerfile/k8s для control-plane.
7. Пересмотреть двойное хранение JWT в web-frontend (httpOnly cookie + localStorage) и передачу токена в query WS.
