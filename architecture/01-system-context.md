# Контекст системы Oncast

Oncast — платформа онлайн-радио: владельцы создают станции, загружают треки, настраивают расписание и очереди, а слушатели подключаются к готовому MP3-потоку. Репозиторий рабочей директории содержит четыре независимых git-проекта:

| Проект | Роль | Технологии |
|---|---|---|
| `control-plane` | Источник истины и API управления | Node.js/TypeScript, Express + tsoa, Prisma/PostgreSQL |
| `radio-engine` | Stateless медиа-воркер эфира | Go 1.25, FFmpeg, MinIO, Redis Streams, Icecast |
| `web-frontend` | Веб-панель управления и публичный плеер | React 19, Vite 7, TanStack Query, Orval, WebSocket |
| `frontend` | Локальный музыкальный прототип (Flutter) | Flutter, SQLite, audioplayers; **в текущей версии не подключён к backend** |

Каждый проект — отдельный git-репозиторий под организацией `MTUCI-Project` (`git remote -v`), версионирование и релизы не скоординированы между ними.

> ⚠️ Важно: `web-frontend` — реальный клиент `control-plane`. `frontend` (Flutter) в HEAD ветки `main` работает только с локальной SQLite-библиотекой: авторизация и регистрация имитируются, HTTP/WebSocket-слой удалён из дерева (сохранился лишь в git-истории). Все стрелки от мобильного клиента к backend ниже — **планируемые/исторические**, а не работающие в текущем коде.

## 1. Контекстная диаграмма (C4 Level 1)

```mermaid
flowchart TB
    OWNER[Владелец станции\nвеб-панель / мобильное приложение]
    LISTENER[Слушатель\nпубличная страница / плеер]
    ADMIN[Администратор\nмодерация, RBAC, engine-events]
    TTS["Внешний TTS-воркер\n(не в этой рабочей директории)"]

    subgraph SYSTEM["Система Oncast"]
      WEB[web-frontend\nReact SPA]
      MOB[frontend\nFlutter client]
      CP[control-plane\nбизнес-логика + API + WS]
      RE[radio-engine\nаудио-конвейер]
    end

    subgraph INFRA["Инфраструктура"]
      PG[(PostgreSQL)]
      RD[(Redis 7\nStreams · кэш · rate limit · blacklist)]
      S3[(MinIO / S3\nаудиофайлы)]
      ICE[Icecast\nMP3 mount points]
      PROM[Prometheus]
    end

    OWNER --> WEB
    OWNER --> MOB
    ADMIN --> WEB
    LISTENER --> WEB
    WEB -->|REST + WS| CP
    MOB -.->|"планируемый/исторический REST;\nв текущей сборке отсутствует"| CP
    CP --> PG
    CP --> RD
    CP --> S3
    CP -->|HTTP command API| RE
    CP -->|XADD tts.requests| RD
    TTS -->|XADD tts.events| RD
    RE --> RD
    RE --> S3
    RE -->|Icecast source PUT| ICE
    LISTENER -->|HTTP audio stream| ICE
    RE --> PROM
```

## 2. Контейнерная диаграмма (C4 Level 2)

```mermaid
flowchart LR
    subgraph CLIENTS["Клиенты"]
      SPA["web-frontend\n5173 dev / static dist"]
      FL["frontend\nFlutter (локальный прототип)"]
    end

    subgraph BACKEND["Backend"]
      API["control-plane\n:3000\nExpress + tsoa + WS"]
      WORK["radio-engine\n:8080\nHTTP API + station goroutines"]
    end

    subgraph DATA["Данные"]
      PG[("PostgreSQL\n11 моделей")]
      RDS[("Redis\nradio.events · tts.*\nblacklist · rate limits")]
      MIN[("MinIO\noncast-media / music / alerts")]
    end

    subgraph DELIVERY["Доставка эфира"]
      IC[(Icecast :8000)]
      LIS[Слушатели]
    end

    SPA -->|"REST /users, /stations, /queue, /library, /admin"| API
    SPA -->|"WS /ws/stations/:id/runtime\n/ws/public/stations/:slug/runtime"| API
    FL -.->|"REST только в git-истории;\nтекущая сборка автономна"| API
    API --> PG
    API --> RDS
    API --> MIN
    API -->|"PUT/POST /v1/stations/..."| WORK
    WORK --> RDS
    WORK --> MIN
    WORK -->|HTTP PUT source| IC
    IC --> LIS
```

Ключевой принцип: **`control-plane` владеет состоянием, `radio-engine` исполняет эфир**. Движок получает только окно до 5 треков, команды и объявления; после рестарта backend заново создаёт станции и применяет очереди. Это позволяет масштабировать медиа-воркеров горизонтально и пересоздавать их без потери бизнес-данных.

## 3. Поток: создание станции и запуск эфира

```mermaid
sequenceDiagram
    actor Owner
    participant UI as web-frontend (реальный клиент)
    participant CP as control-plane
    participant DB as PostgreSQL
    participant S3 as MinIO
    participant RE as radio-engine
    participant IC as Icecast
    participant RDS as Redis radio.events

    Owner->>UI: Создать станцию + плейлист + загрузить трек
    UI->>CP: POST /stations → POST /playlists → POST /items/upload
    CP->>DB: Station / Playlist / PlaylistItem
    CP->>S3: PutObject (bucket, objectKey, versionId)
    Owner->>UI: "В эфир"
    UI->>CP: POST /stations/:id/start
    CP->>DB: desiredState = on_air, activePlaylist
    CP->>RE: PUT /v1/stations/:id (mount, output, transition, profile)
    RE-->>CP: 201/200
    CP->>RE: PUT /v1/stations/:id/queue (≤5 треков, revision++)
    CP->>RE: POST /v1/stations/:id/play
    RE->>S3: GetObject → локальный кеш → ffmpeg decode → PCM → mixer → MP3
    RE->>IC: HTTP PUT /stations/:id.mp3 (source)
    RE->>RDS: XADD track.started / icecast.connected / queue.low
    CP->>RDS: XREAD consumer → EngineEvent + runtimeSnapshot
    CP-->>UI: GET /runtime + WS runtime (раз в 1 с)
```

## 4. Поток: пополнение очереди

```mermaid
flowchart LR
    E[Событие движка\ntrack.finished / queue.low / media.failure] --> R[(Redis Stream\nradio.events)]
    R --> C[Background consumer\ncontrol-plane]
    C --> D[(EngineEvent\ndedup по eventId)]
    C --> S[(Station.runtimeSnapshot)]
    C --> Q[refillQueue()\nокно из 5 треков\nsequential / shuffle]
    Q --> V[queueRevision++]
    V --> API[PUT /v1/stations/:id/queue]
    API --> W[radio-engine\nтолько будущая очередь\nтекущий трек не прерывается]
```

Если заменить очередь с устаревшим `revision`, движок вернёт `409 stale_revision`. Строгий JSON-контракт не допускает лишних полей в `tracks[]` — `durationMs` передаётся только в `metadata` строкой.

## 5. Поток: объявления и TTS

```mermaid
flowchart TB
    A1[POST /announcements/audio\nmultipart file] --> A2[MinIO + AnnouncementJob ready]
    A2 --> A3[POST /v1/stations/:id/announcements\ncommandId audio:jobId]
    A3 --> A4[Job status = sent]
    B1[POST /announcements/tts\ntext ≤ 2000, ru-RU] --> B2[Job generating\nXADD tts.requests]
    B2 --> B3[Внешний TTS-сервис]
    B3 --> B4[XADD tts.events ready/failed]
    B4 --> B5[Consumer control-plane\nmarkTtsReady]
    B5 --> A3
    A3 --> M[radio-engine mixer\nducking/EQ поверх музыки]
```

Объявления в движке дедуплицируются по `commandId` (FIFO до 32) и продолжают микшироваться даже при `stop` — останов cleared только музыкальную очередь.

## 6. Границы ответственности

| Область | Владелец | Комментарий |
|---|---|---|
| Пользователи, роли, права | `control-plane` | 28 permission keys, argon2 + JWT + Redis-blacklist |
| Станции, плейлисты, расписание | `control-plane` | Prisma/PostgreSQL, soft-delete |
| Метаданные треков и S3-ключи | `control-plane` | загрузка через multer + ffprobe |
| Текущий трек, прогресс, ошибки эфира | `control-plane` (проекция) | строится из Redis Stream + `runtimeSnapshot` |
| PCM, crossfade, ducking, MP3-кодирование | `radio-engine` | только в памяти процесса |
| Icecast source-соединение | `radio-engine` | один mount на станцию |
| Доставка слушателю | Icecast | отдельный ingress, в prod-compose не проброшен |
| WebSocket runtime | `control-plane` | ручная реализация, рассылка раз в 1 с |
| Аудиоплеер | web-frontend | прямой stream URL, прогресс из runtime backend |
| Локальная музыка Flutter | `frontend` | автономный прототип: SQLite + `DeviceFileSource`, без связи с эфиром |

## 7. Общие соглашения

- **Идентификаторы станции:** один `stationId` (UUID) используется в БД, в URL движка и в mount `/stations/{id}.mp3`; публичный доступ — по `slug`.
- **Корреляция:** `x-request-id` / `X-Request-ID` в HTTP, `correlationId` в событиях и `EngineEvent.correlationId` в БД.
- **Ошибки API:** единый envelope `{"error":{code,message,details,requestId}}`.
- **Идемпотентность:** `eventId` событий движка уникален в `EngineEvent`; `commandId` объявлений дедуплицируется в движке; `revision` очереди строго монотонен.
- **Realtime:** WS — только чтение состояния; все команды идут через REST control-plane.
- **Версионирование:** `/v1` только у внутреннего API `radio-engine`; публичный API control-plane не версионирован, OpenAPI генерируется из tsoa-контроллеров.

## 8. Транспорт и порты (dev)

| Сервис | Порт | Назначение |
|---|---|---|
| control-plane | 3000 | REST (`/docs` — Swagger только не в prod), WS |
| web-frontend | 5173 | Vite dev server; CORS backend захардкожен на этот адрес |
| web-frontend preview | 4173 | статика сборки |
| radio-engine | 8080 | внутренний HTTP command API, health, metrics |
| Icecast | 8000 | source и listener stream |
| PostgreSQL | 5432 | basic данные |
| Redis | 6379 | streams, кэш, rate limits, blacklist |
| MinIO | 9000 / 9001 | S3 API / console |
| Adminer / RedisInsight | 8080 / 8001 | dev-инструменты (конфликт порта 8080 с web preview — только в разных стеках) |
