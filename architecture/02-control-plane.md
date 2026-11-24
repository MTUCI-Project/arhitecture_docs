# `control-plane` — backend управления Oncast

> Единая точка бизнес-логики и источник истины: пользователи, RBAC, станции, плейлисты, расписание, библиотека, объявления, аудиособытия. Аудио в реальном времени исполняет `radio-engine`.

## 1. Роль и стек

Источник: `control-plane/README.md:1-4,55-66`, `docs/README.md:1-11`.

| Категория | Технология (`package.json`) |
|---|---|
| Язык | TypeScript 5.7, CommonJS, ES2022, `strict: true`, decorators (`experimentalDecorators`, `emitDecoratorMetadata`) |
| HTTP | Express 4.19, cookie-parser, cors, multer 2.0 (`memoryStorage`) |
| API-кодогенерация | tsoa 7.0.0-alpha, reflect-metadata, swagger-ui-express; OpenAPI и роуты в `src/generated` |
| БД | PostgreSQL, Prisma 5.18, `prisma-erd-generator` |
| Кэш/очереди | Redis 7, ioredis 5.9, `rate-limiter-flexible` 9.1 |
| Хранилище | MinIO S3-compatible, `minio` 8.0.6 |
| Аудио | `ffprobe-static` 3.1 (длительность файла) |
| Auth | argon2 0.44, jsonwebtoken 9, uuid 13, Redis-.blacklist |
| Валидация | zod 3.23 + валидация tsoa |
| Логи | pino 9, pino-http 10, pino-pretty, rotating-file-stream |
| Тесты | vitest 4, supertest 7, tsx 4 |
| WebSocket | реализован вручную, без библиотеки `ws` |

Ключевые скрипты: `dev` = `tsoa:gen && tsx watch src/server.ts`, `build` = `tsc`, `start` = `node dist/server.js`, `tsoa:gen` = `tsoa spec && tsoa routes`, `test` = `vitest`, `docker` = `./start-docker.sh`.

## 2. Слои и структура

```mermaid
flowchart TB
    CLIENT[web-frontend / mobile / публичные клиенты]
    subgraph CP["control-plane"]
        direction TB
        MW["app.ts: requestId → pinoHttp → json(2mb) → urlencoded → cookieParser\nrate limits → CORS"]
        GW["http/tsoa: authentication · guards · context\nRegisterRoutes (generated)"]
        CTRL["http/controllers: auth · users · radio · queue · library · admin · health\nhttp/dto + http/schemas (zod)"]
        DOM["domain:\nauth · users · health\nradio (station.catalog, playback, playlist,\nschedule, announcement, nowPlaying, dashboard,\ntrackLibrary, runtime)"]
        INF["lib: prisma · redis · minio\nstorage/media: audio.service · keyBuilder\nHTTP client: radio/engine.client"]
        GEN["generated/routes.ts · generated/swagger.json\n(не редактируются)"]
    end
    CLIENT --> MW --> GW --> CTRL --> DOM --> INF
    GW --- GEN
```

Отдельного repository-слоя нет — Prisma Client используется напрямую в сервисах (и частично в admin-контроллере): `src/lib/prisma.ts`, `src/http/controllers/admin.controller.ts:20`. `station.service.ts` — тонкий фасад-реэкспорт (`src/domain/radio/station.service.ts:1-8`).

tsoa — единственный источник роутинга: старые Express-роутеры в `createApp()` не монтируются (`README.md:89-99`, `src/app.ts:93-106`). Любое изменение API требует `npm run tsoa:gen`, иначе `src/generated/*` расходится с контроллерами.

## 3. Запуск и жизненный цикл

```mermaid
sequenceDiagram
    participant OS as SIGINT/SIGTERM
    participant S as server.ts
    participant A as createApp()
    participant M as MinIO
    participant R as startRadioRuntime()
    participant W as Radio WebSocket
    participant H as http.Server

    S->>A: Express + middleware + RegisterRoutes
    S->>M: ensureBucket()
    S->>R: 2 consumer-а (engine events, tts events)
    R->>R: reconcileOnAirStations() при старте
    R->>R: setInterval 60 с — reconcileDailySchedules()
    S->>H: listen(PORT)
    S->>W: attachRadioWebSocketServer(server)
    W->>W: setInterval 1000 мс — рассылка runtime
    OS->>S: сигнал
    S->>R: stop consumers
    S->>W: close sockets + clear interval
    S->>H: server.close()
    S->>S: prisma.$disconnect(), redis.disconnect(), exit(0)
    Note over S: принудительный exit(1) через 10 с
```

Источник: `src/server.ts:10-60`, `src/domain/radio/runtime.service.ts:262-283`, `src/http/ws/radio.ws.ts:181-238`.

`createApp()` (`src/app.ts:26-109`): CORS жёстко на `http://localhost:5173`, `credentials: true`; `trust proxy` закомментирован; `app.disable('x-powered-by')`; Swagger `/docs` только не в production; rate limits `/auth` (120/60 s), `/auth/login` (20/60 s по IP, 10/60 s по email), general (120/60 s); в конце `notFoundMiddleware` и `errorMiddleware`.

## 4. REST API

63 зарегистрированных маршрута в `src/generated/routes.ts:353-2343`, 7 контроллеров. Группы:

| Группа | Представительные пути | Ключевые права |
|---|---|---|
| Auth | `POST /auth/register|login|refresh|logout` | public / refresh cookie / `cookieAuth` |
| Users | `GET /users/me`, `GET /users/:id` | `auth.load_permissions`, `optionalCookieAuth` |
| Radio (публичные) | `GET /public/stations/:slug`, `.../runtime`, `.../current-track` | public |
| Radio (владелец) | `GET/POST /stations`, `GET/PATCH/DELETE /stations/:id`, `/dashboard`, `/runtime`, `/current-track`, `POST /start|stop|skip`, `/active-playlist`, `/schedule/daily`, `/playlists`, `/playlists/:id/items/upload|reorder`, `/announcements/audio|tts`, `GET /announcements/:id` | `stations.*`, `runtime.read`, `playlists.*`, `schedules.manage`, `announcements.manage` |
| Queue | `GET /stations/:stationId/queue`, `PATCH /queue/reorder`, `POST /queue/next|shuffle`, `DELETE /queue/items/:itemId` | `queue.read`, `queue.manage` |
| Library | `GET /library/tracks`, `GET/PATCH/DELETE /library/tracks/:id` | `library.read`, `library.manage` |
| Health | `GET /health`, `/db/ping`, `/storage/ping`, `/redis/ping` | — |
| Admin | `/admin/users*`, `/admin/roles`, `/admin/permissions`, `/admin/stations*`, `/admin/engine-events` | `users.*`, `roles.*`, `permissions.read`, `stations.read_all|manage_all`, `engine_events.read_all` |

Подробности — `docs/api.md:9-134`, `README.md:113-211`. OpenAPI генерируется в `src/generated/swagger.json` (`servers: ['/']`).

### Единый формат ошибок

```json
{ "error": { "code": "...", "message": "...", "details": {}, "requestId": "..." } }
```

Маппинг в `src/http/middlewares/error.middleware.ts`: `ValidateError` → 400 `VALIDATION_ERROR`; `ApiError` → его status/code; `ZodError` → 400; `SyntaxError` JSON → 400 `INVALID_JSON`; JWT → 401 `TOKEN_EXPIRED` / `TOKEN_NOT_ACTIVE` / `INVALID_TOKEN`; Prisma `P2002/P2003` → 409 `CONFLICT`, `P2025` → 404 `NOT_FOUND`, прочие → 400; fallback → 500 `INTERNAL_SERVER_ERROR`. `requestIdMiddleware` берёт `x-request-id` (≤100 символов) или генерирует UUID.

## 5. Auth и RBAC

### Модель прав

- Enum `Permission` — 28 ключей: `users.*`, `roles.*`, `permissions.read`, `stations.*`, `runtime.read`, `playlists.*`, `library.*`, `queue.*`, `schedules.manage`, `announcements.*`, `engine_events.*`: `src/domain/auth/permissions.ts:8-47`.
- Системные роли: `admin` (все права), `moderator` (read/moderation), `user` (базовая при регистрации): `permissions.ts:54-58,101-129`, `docs/rbac.md:11-18`.
- `POST /auth/register` сам создаёт роль `user`, её права и assignment — защита от невыполненного seed: `auth.service.ts:12-67,88`.
- Seed создаёт permissions, 3 роли и при `SEED_DEV_USERS=true` пользователей admin/user/deleted: `prisma/seed.ts:113-217`.
- Права загружаются из БД: `RoleAssignment → Role → RolePermission → Permission` (`src/domain/auth/principal.ts:5-28`).
- Ownership: `ensureStationOwner()` (`ownerId === userId`, `deletedAt: null`) и `ensurePlaylistOwner()`: `station.shared.ts:106-127`.

### Токены и сессии

```mermaid
sequenceDiagram
    participant C as Клиент
    participant A as /auth/*
    participant J as TokenService
    participant RD as Redis blacklist
    participant DB as PostgreSQL

    C->>A: register/login (?tokens=body для небраузерных)
    A->>DB: argon2 verify, роли/permissions
    A->>J: signAccessToken(900 s) + signRefreshToken(30 дней)\npayload {sub, jti, iat, exp}
    J-->>A: JWT
    A-->>C: httpOnly cookies accessToken/refreshToken\n(secure только в prod, sameSite=lax) + roles/permissions
    C->>A: /auth/refresh
    A->>J: verifyRefreshToken → revoke old jti → sign pair
    A->>RD: bl:refresh:<jti> / bl:access:<jti> до exp
    C->>A: logout
    A->>J: отзыв обоих jti
    A-->>C: очистка cookies
```

- Отзыв: Redis `bl:access:<jti>`, `bl:refresh:<jti>` со TTL до `exp`; проверка при каждой верификации: `tokenBlacklist.service.ts:7-28`.
- Cookies: `httpOnly`, `secure` только в production, `sameSite: 'lax'`, `path: '/'`: `auth.controller.ts:209-236`.
- Для небраузерных клиентов: `?tokens=body` или заголовок `X-Client-Type: mobile|bearer`: `auth.controller.ts:43-46,80-88`.
- `tsoa/authentication.ts:71-144`: `cookieAuth` требует токен, проверяет scopes, при нехватке → `403 FORBIDDEN` с `details.required`; `optionalCookieAuth` превращает отсутствие/невалидность в guest; Bearer-fallback только не в production; спец-scope `auth.load_permissions` загружает права в principal.
- Rate limits (см. выше) хранятся в Redis под префиксами `rl:api`, `rl:auth`, `rl:login:ip`, `rl:login:user`; в `NODE_ENV=test` отключены.

## 6. Модель данных

11 моделей, 6 enums в `prisma/schema.prisma`; ERD — `prisma/ERD.svg`.

```mermaid
erDiagram
    User ||--o{ Station : owns
    User ||--o{ RoleAssignment : "assigned"
    Role ||--o{ RoleAssignment : "assigned to"
    Role ||--o{ RolePermission : has
    Permission ||--o{ RolePermission : "used by"
    Station ||--o{ Playlist : contains
    Station ||--o{ DailyScheduleSlot : "scheduled by"
    Station ||--o{ AnnouncementJob : contains
    Station ||--o{ EngineEvent : receives
    Playlist ||--o{ PlaylistItem : contains
    Playlist ||--o{ DailyScheduleSlot : "referenced by"

    User {
        string id PK
        string email UK
        string password_hash
        datetime deletedAt
        boolean isBanned
    }
    Role {
        string id PK
        string key UK
        boolean isSystem
    }
    Permission {
        string id PK
        string key UK
    }
    Station {
        string id PK
        string ownerId FK
        string slug UK
        string mount
        string streamUrl
        string desiredState
        string playbackMode
        int queueRevision
        json runtimeSnapshot
        string lastEngineEventId
        datetime deletedAt
    }
    Playlist {
        string id PK
        string stationId FK
        datetime deletedAt
    }
    PlaylistItem {
        string id PK
        string playlistId FK
        int position
        string bucket
        string objectKey
        string versionId
    }
    DailyScheduleSlot {
        string id PK
        string stationId FK
        string playlistId FK
        int startMinute
    }
    AnnouncementJob {
        string id PK
        string stationId FK
        string kind
        string status
    }
    EngineEvent {
        string id PK
        string eventId UK
        string type
        string stationId
        bigint sequence
        string status
    }
```

Enums: `StationDesiredState { idle, on_air, stopped }`, `PlaybackMode { sequential, shuffle }`, `PlaylistSwitchMode { after_current, immediate }`, `AnnouncementKind { uploaded_audio, tts }`, `AnnouncementStatus { queued, generating, ready, failed, sent }`, `EngineEventStatus { received, processed, failed }`.

Особенности:

- `Station`: `timezone` default `Europe/Moscow`, `outputBitrateKbps` 192, `transitionDefaults Json?`, `announcementProfile Json?`, `activePlaylistId` / `pendingPlaylistId`, `queueRevision` (0), `shuffleCursor Json?`, `runtimeSnapshot Json?`, soft-delete.
- `PlaylistItem`: unique `[playlistId, position]`, S3-координаты `bucket/objectKey/versionId`, `metadata Json`.
- `DailyScheduleSlot`: unique `[stationId, startMinute]`.
- `EngineEvent.eventId` unique — идемпотентность обработки событий движка.
- FK: в основном `onDelete: Cascade`; playlist stations — `SetNull`, EngineEvent.station — `SetNull`.
- Начальная миграция `20260623000000_initial_oncast/migration.sql` — «чистая» схема, отказ от миграции предыдущего проекта.

## 7. Интеграция с `radio-engine`

HTTP-клиент: `src/domain/radio/engine.client.ts`; контракты: `docs/engine-contract.md`, `docs/contracts.md:127-159`.

```mermaid
sequenceDiagram
    participant U as Пользователь (HTTP)
    participant S as Playback/service
    participant DB as Postgres
    participant EC as engine.client.ts (fetch)
    participant RE as radio-engine
    participant RDS as Redis Stream radio.events
    participant C as control-plane consumer

    U->>S: POST /stations/:id/start
    S->>DB: desiredState = on_air
    S->>EC: upsertStation + replaceQueue + play
    EC->>RE: PUT /v1/stations/:id\nPUT /queue (revision+1)\nPOST /play
    RE->>RDS: XADD station.* / track.* / queue.low
    U->>S: GET /runtime (или WS push раз в 1 с)
    S->>RDS: XREVRANGE ... COUNT ≤250
    S->>DB: гидрация метаданных из PlaylistItem
    S-->>U: StationRuntimeDTO {currentTrack, progress, source}
    C->>RDS: XREAD BLOCK 5000 COUNT 10
    C->>DB: EngineEvent (dedup по eventId) + runtimeSnapshot
    C->>EC: refillQueue() на queue.low / track.finished / media.failure
    EC->>RE: PUT /queue (новый revision)
```

Вызовы engine: `PUT/GET/DELETE /v1/stations/{id}`, `PUT /v1/stations/{id}/queue`, `POST .../play|stop|skip`, `POST .../announcements`. Общий `request()` добавляет `Content-Type: application/json` и `Authorization: Bearer <RADIO_ENGINE_TOKEN>`, при `!ok` бросает Error с телом, `204`/пустое тело → `undefined`.

**Жёсткое правило совместимости**: `toEngineTrackPayload()` отправляет только `{itemId, media, title, artist, metadata, transitionIn}`; top-level `durationMs` вызывает `400 invalid_json` у движка (`DisallowUnknownFields`). Длительность передаётся строкой в `metadata.durationMs`: `engine.client.ts:9-41`, `docs/engine-contract.md:27-59`, тест `src/tests/domain/engine.client.test.ts:5-42`.

Формирование окна (`playback.service.ts:153-298`):

- sequential — 5 треков вокруг `shuffleCursor.nextIndex`, курсор сохраняется в `Station.shuffleCursor`;
- shuffle — Fisher–Yates через `crypto.randomInt`, `seed = randomUUID()`, в курсоре `order/nextIndex/seed/playlistId/updatedAt`;
- `transitionIn` жёстко `{type:'crossfade', durationMs:2500}` для каждого трека, хотя `transitionDefaults` станции уходит в `upsertStation`;
- `refillQueue()` инкрементирует `queueRevision` и не отправляет запрос, если `desiredState !== 'on_air'`;
- mount = `/stations/{id}.mp3`, stream URL = `${PUBLIC_STREAM_BASE_URL}/stations/{id}.mp3`: `station.shared.ts:93-99`.

### Обработка событий движка

Поддерживаемые типы (`docs/radio-engine-events.md`): `track.started|playing` (state=playing, current track), `track.finished` (current → previous, refill), `queue.low` (refill, не сбрасывает трек), `queue.updated` (queue hints), `station.started|stopped`, `media.failure` (current=null, frontend-visible ошибка, refill, санитайзинг кода/сообщения без stack traces).

Два пути:

1. **Background consumer** (`runtime.service.ts:102-171`): дедуп по `eventId` через `EngineEvent`, payload, `runtimeSnapshot`, `lastEngineEventId`, refill, статус `processed`.
2. **HTTP/WS runtime** (`nowPlaying.service.ts:265-386`): `XREVRANGE ENGINE_EVENTS_STREAM + - COUNT ≤250` (до 1000), reverse scan с queue-hints; terminal-события означают отсутствие текущего трека; fallback на `runtimeSnapshot`, `source: redis|snapshot|none`.

Нормализация: `elapsedMs = max(0, now - startedAt)`, `progress = min(1, elapsedMs/durationMs)`, недостающие title/artist/duration подтягиваются из `PlaylistItem`: `nowPlaying.service.ts:46-133`.

### TTS и объявления

```mermaid
flowchart LR
    A[POST /announcements/audio] --> B[Upload MinIO\nAnnouncementJob ready] --> C[sendAnnouncementToEngine] --> D[status=sent]
    E[POST /announcements/tts] --> F[Job generating\nlanguage ru-RU] --> G[(XADD tts.requests)]
    G --> H[Внешний TTS-воркер\n(в этом репозитории нет)] --> I[(XADD tts.events)]
    I --> J[Consumer tts.events] --> K[markTtsReady/Failed] --> C
    C --> L[engine POST /announcements\ncommandId audio:|tts:\nmetadata.announcementJobId]
```

Ключи S3: `stations/<station>/playlists/<playlist>/items/<item>.<ext>`, `.../announcements/<job>.<ext>`, `.../tts/<job>.mp3`: `storage/media/keyBuilder.ts:17-44`.

## 8. WebSocket

`src/http/ws/radio.ws.ts` — ручная реализация RFC6455 без библиотеки `ws`.

| Канал | URL | Авторизация |
|---|---|---|
| Приватный | `ws://.../ws/stations/:id/runtime` | `?token=` или cookie `accessToken`; проверка JWT, пользователя и `runtime.read` + owner |
| Публичный | `ws://.../ws/public/stations/:slug/runtime` | только `isPublic` |

- Handshake: `Sec-WebSocket-Accept = base64(sha1(key + GUID))`, ответ `101`; кадры <126, <65536, 64-bit length.
- Сервер → клиент: `hello {stationId, public}` сразу; `runtime {stationId, data}` ~раз в секунду; `station.error {stationId, error}` при новой frontend-visible ошибке (`docs/websocket.md`); тип `ping` есть только в DTO и не отправляется.
- Дедупликация ошибок по `code|message|itemId|occurredAt` (на клиенте — `lastErrorKey`).
- Inbound-команды не поддерживаются — только close-кадры; управление через HTTP API (`docs/websocket.md:81-92`).
- Каждые 1000 мс для каждого клиента вызывается `loadRuntime()` (Redis `XREVRANGE` + запросы к БД) — при ошибке клиент удаляется и socket.destroy().
- При ошибке авторизации — `401 Unauthorized`, неизвестный путь — `404 Not Found`.

## 9. Фоновые задачи и конфигурация

| Задача | Триггер | Действие |
|---|---|---|
| Engine-event consumer | `XREAD BLOCK 5000 COUNT 10 STREAMS radio.events` | persist `EngineEvent`, `runtimeSnapshot`, refill, TTS-status |
| TTS-event consumer | `XREAD BLOCK 5000 COUNT 10 STREAMS tts.events` | `markTtsReady/markTtsFailed` → отправка в engine |
| reconcile on-air | один раз при старте | `upsertStation → refillQueue → play` для всех `desiredState=on_air` |
| reconcile schedules | `setInterval 60 000` (`unref`) | применяет расписание и меняет active playlist |
| WS runtime push | `setInterval 1000` | `runtime` / `station.error` всем клиентам |
| Rate limiter | по запросу | Redis `RateLimiterRedis` |

Для блокирующих `XREAD` создаются отдельные ioredis-клиенты (`maxRetriesPerRequest: null`). Consumer groups не используются; `lastId` начинается с `0-0` при каждом старте — идемпотентность через `eventId` и статус job.

Переменные окружения (`src/config/env.ts` валидирует zod, при ошибке `process.exit(1)`): `NODE_ENV`, `PORT=3000`, `LOG_LEVEL`, `LOG_TO_FILE` (дефолт true в схеме, false в `.env.example`), `LOG_DIR`, ротация логов; `DATABASE_URL`; `REDIS_HOST/PORT`, `ENGINE_EVENTS_STREAM=radio.events`, `TTS_REQUESTS_STREAM=tts.requests`, `TTS_EVENTS_STREAM=tts.events`, `STREAM_CONSUMER_NAME`; `MINIO_*` (`MINIO_BUCKET=oncast-media`, `MAX_UPLOAD_BYTES=104857600`, `MAX_AUDIO_DURATION_SEC=21600`); `RADIO_ENGINE_URL=http://127.0.0.1:8080`, `RADIO_ENGINE_TOKEN`, `PUBLIC_STREAM_BASE_URL=http://localhost:8000`, `STATION_LIMIT_PER_USER=10`; `JWT_*` (secret min 32, access 900 s, refresh 2 592 000 s); seed-переменные.

Логирование: два pino-логгера (`app.log` + `error.log` от warn, `access.log` + `error.log` от warn), dev — pino-pretty, ротация gzip; redaction `authorization`, `cookie`, `set-cookie`; `customProps` добавляет requestId/userId/userRole/remoteAddress (но `userRole` пустой — см. ограничения).

## 10. Развёртывание и тесты

- Dev-инфраструктура (`docker-compose.dev.yml`, `start-docker.sh`): MinIO (9000/9001), PostgreSQL 15 (5432, admin/admin123/db), Adminer (8080), Redis 7 с AOF (6379), RedisInsight (8001).
- Production: `npm run build` → `dist/server.js` → `npm start`; Swagger выключен, secure cookies включены. **Нет** Dockerfile, k8s-манифестов, production-compose; `prisma:migrate` использует `prisma migrate dev`.
- `radio-engine` в compose не описан — поднимается отдельно и должен быть доступен по `RADIO_ENGINE_URL`.
- Тесты: 26 файлов в `src/tests`, vitest + supertest + моки Prisma/Redis/MinIO/JWT; coverage v8, исключены `src/generated/**`, `dist/**`, `config/**`.

## 11. Известные ограничения

1. Изменения API требуют `npm run tsoa:gen`; иначе `src/generated/*` расходятся с контроллерами.
2. engine-contract требует строгого набора полей: лишний top-level `durationMs` в `tracks[]` ломает запрос (`400 invalid_json`).
3. В документации `mount: "/stations/{stationId}"`, в коде — `/stations/{stationId}.mp3`; `DELETE` и `GET /v1/stations/{id}` реализованы, но не описаны.
4. `transitionIn` захардкожен (`crossfade/2500`), хотя `transitionDefaults` станции передаётся в `upsertStation`.
5. Banned-пользователь не может войти (`403 BANNED`), но уже выданный токен продолжает работать: `expressAuthentication` проверяет только `deletedAt`, guard `requireNotBanned` не вызывается.
6. `engine_events.read` есть у роли `user`, но owner-endpoint отсутствует; используется только admin `engine_events.read_all`.
7. Consumer `extractNowPlaying()` не обрабатывает `media.failure`, поэтому `visibleError` не попадает в `runtimeSnapshot`; прямой reverse-scan в `nowPlaying` его видит.
8. WS без inbound-команд и без реальных ping; рассылка — опрос runtime раз в секунду **на каждого клиента**.
9. CORS захардкожен на `http://localhost:5173`; `trust proxy` отключён — за reverse proxy IP-лимиты видят адрес прокси.
10. Медиа валидируется по MIME multipart без проверки magic bytes (`file-type`/`sharp` объявлены, но не используются).
11. `STREAM_CONSUMER_NAME`, `MINIO_PRESIGN_EXPIRES` объявлены, но не применяются; `pendingPlaylistId/pendingSwitchMode` только очищаются.
12. В `package.json` ключ `prisma:seed` продублирован вне `scripts`.
13. Нет production deployment-конфигурации и миграции для prod (`prisma migrate dev`).
14. `pinoHttp.customProps` читает `req.user?.role`, которого нет в `Principal` — поле `userRole` в логах пустое.
