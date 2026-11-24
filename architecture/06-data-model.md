# Модель данных и состояние

Система использует четыре разных типа хранилищ с чётким разделением ответственности:

| Хранилище | Кто владеет | Что хранится | Живучесть |
|---|---|---|---|
| PostgreSQL | `control-plane` | Пользователи, RBAC, станции, плейлисты, треки, расписания, объявления, события | Durable |
| Redis Streams | общая шина: `radio-engine` пишет, `control-plane` читает | `radio.events`, `tts.requests`, `tts.events` | Поток событий (без MAXLEN) |
| Redis (другие ключи) | `control-plane` | `bl:access:*`, `bl:refresh:*`, `rl:*` | TTL / скользящее окно |
| MinIO / S3 | `control-plane` пишет, `radio-engine` читает | Аудиофайлы треков и объявлений | Durable |
|Disk cache + RAM | `radio-engine` | Скачанные медиа, декодированный PCM, состояние станций | До рестарта процесса |
| SQLite | `frontend` (Flutter) | Локальная музыка, плейлисты, слоты календаря | Только на устройстве, не связано с эфиром |

## 1. Durable-модель `control-plane`

11 моделей, 6 enums (`prisma/schema.prisma`), ERD — `prisma/ERD.svg`.

```mermaid
erDiagram
    User ||--o{ Station : "ownerId (CASCADE)"
    User ||--o{ RoleAssignment : "userId (CASCADE)"
    User ||--o{ RoleAssignment : "createdById (SET NULL)"
    Role ||--o{ RoleAssignment : "roleId (CASCADE)"
    Role ||--o{ RolePermission : "roleId (CASCADE)"
    Permission ||--o{ RolePermission : "permissionId (CASCADE)"
    Station ||--o{ Playlist : "stationId (CASCADE)"
    Station ||--o{ DailyScheduleSlot : "stationId (CASCADE)"
    Station ||--o{ AnnouncementJob : "stationId (CASCADE)"
    Station ||--o{ EngineEvent : "stationId (SET NULL)"
    Playlist ||--o{ PlaylistItem : "playlistId (CASCADE)"
    Playlist ||--o{ DailyScheduleSlot : "playlistId (CASCADE)"
    Station |o--o{ Playlist : "activePlaylistId / pendingPlaylistId (SET NULL)"

    User {
        uuid id PK
        string email UK
        string password_hash "argon2"
        string displayName
        datetime deletedAt "soft delete"
        boolean isBanned
    }
    Role {
        uuid id PK
        string key UK "admin, moderator, user"
        boolean isSystem
    }
    Permission {
        uuid id PK
        string key UK "28 ключей"
    }
    RolePermission {
        uuid id PK
        uuid roleId FK
        uuid permissionId FK
    }
    RoleAssignment {
        uuid id PK
        uuid userId FK
        uuid roleId FK
        uuid createdById FK
    }
    Station {
        uuid id PK
        uuid ownerId FK
        string slug UK
        string mount "/stations/{id}.mp3"
        string streamUrl
        enum desiredState "idle, on_air, stopped"
        enum playbackMode "sequential, shuffle"
        int outputBitrateKbps "192"
        json transitionDefaults
        json announcementProfile
        uuid activePlaylistId FK
        uuid pendingPlaylistId FK
        enum pendingSwitchMode
        int queueRevision "0"
        json shuffleCursor "order,nextIndex,seed,playlistId,updatedAt"
        json runtimeSnapshot
        uuid lastEngineEventId
        datetime deletedAt
    }
    Playlist {
        uuid id PK
        uuid stationId FK
        string name
        datetime deletedAt
    }
    PlaylistItem {
        uuid id PK
        uuid playlistId FK
        int position "unique(playlistId,position)"
        string title
        string artist
        int durationMs
        string bucket
        string objectKey
        string versionId
        json metadata
    }
    DailyScheduleSlot {
        uuid id PK
        uuid stationId FK
        uuid playlistId FK
        int startMinute "unique(stationId,startMinute)"
        string label
    }
    AnnouncementJob {
        uuid id PK
        uuid stationId FK
        enum kind "uploaded_audio, tts"
        enum status "queued, generating, ready, failed, sent"
        boolean autoplay
        string text
        string voiceId
        string language "ru-RU"
        string bucket
        string objectKey
        string versionId
        int durationMs
        string errorCode
        string errorMessage
        datetime sentAt
    }
    EngineEvent {
        uuid id PK
        string eventId UK "идемпотентность"
        string type
        string stationId
        string engineStationId
        string instanceId
        bigint sequence
        string correlationId
        json payload
        enum status "received, processed, failed"
        datetime occurredAt
        datetime processedAt
    }
```

### Ключевые инварианты

- `PlaylistItem.position` уникален в рамках плейлиста; полный порядок проверяется сервисом `playlistOrder.service.ts` (`INVALID_ITEM_ORDER`).
- `DailyScheduleSlot.startMinute` уникален для станции; слоты проверяются на принадлежность (`INVALID_SCHEDULE`), максимум 24 в запросе.
- `EngineEvent.eventId` уникален — дедупликация_at-least-once доставки из движка.
- `Station.queueRevision` строго монотонен; движок отвергает `revision <= current` (`409 stale_revision`).
- Soft-delete: `User.deletedAt`, `Station.deletedAt`, `Playlist.deletedAt`; `optionalCookieAuth` и `authentication` считают удалённого пользователя гостем/неавторизованным.
- `Station.runtimeSnapshot` и `shuffleCursor` — denormalized проекции, которые не являются источником истины для плейлиста, но ускоряют построение runtime.

## 2. Runtime-состояние `radio-engine`

```mermaid
classDiagram
    class Manager {
        -stations : map station to runner
        -maxStations : int
        -publisher : Publisher
        -metrics : Metrics
        +upsertStation(id, config)
        +replaceQueue(id, revision, tracks)
        +deleteStation(id)
        +ready() ReadyStatus
    }
    class Station {
        -config : Config
        -mode : idle, playing or stopped
        -current : Track
        -pending : up to 5 tracks
        -revision : int
        -announcements : up to 32
        -currentAnnouncement : Announcement
        -seenCommands : set of commandId
        -sequence : uint64
        -connected : bool
        -lastError : string
        +runEventLoop20ms()
        +play()
        +stop()
        +skip()
        +emit(type, payload)
    }
    class Queue {
        -tracks : Track list
        -revision : int
        +replace(newRevision, tracks)
    }
    class Announcements {
        -queue : FIFO up to 32
        -commandIds : set of string
    }
    class IcecastSource {
        -conn : net.Conn
        -encoder : Encoder
        +connect()
        +reconnect3s()
    }
    Manager "1" o-- "0..20" Station
    Station *-- Queue
    Station *-- Announcements
    Station --> IcecastSource
```

Все состояния — в памяти; mutex'ы: RWMutex в `Manager`/`Station`, локальные данные рендер-цикла не разделяются между горутинами. После рестарта движка `control-plane` делает `reconcileOnAirStations()`: `upsertStation → refillQueue → play`.

## 3. Событийные модели

### Envelope события `radio-engine` (`internal/events/events.go:19-28`)

| Поле | Тип | Смысл |
|---|---|---|
| `eventId` | UUID | дедупликация в `EngineEvent` |
| `type` | string | `track.started`, `queue.low`, `media.failure`, ... |
| `stationId` | string | ID станции |
| `instanceId` | string | реплика движка |
| `sequence` | uint64 | монотонный номер в рамках станции |
| `timestamp` | RFC3339 | время события |
| `correlationId` | string | из `X-Request-ID` / поля `correlationId` запроса |
| `payload` | JSON-строка | типозависимые данные |

```mermaid
flowchart LR
    E[Station.emit\nsequence++] --> CH[chan 8192]
    CH --> W[Dispatcher goroutine]
    W -->|XADD radio.events\nretry backoff 100 мс → 5 с| ST[(Redis Stream)]
    ST --> C1[Background consumer\nEngineEvent + runtimeSnapshot\nrefill]
    ST --> C2[nowPlaying.service\nXREVRANGE COUNT ≤250\nRuntimeDTO]
    C2 --> WS[WS / HTTP runtime]
```

Поток пишется без `MAXLEN` и без consumer groups. `control-plane` читает с `lastId = 0-0` при каждом старте, поэтому идемпотентность обеспечивается `eventId` и статусами `AnnouncementJob`.

### Redis-ключи `control-plane`

| Ключ | Тип | Назначение |
|---|---|---|
| `radio.events` (`ENGINE_EVENTS_STREAM`) | Stream | события движка |
| `tts.requests` | Stream | задачи синтеза речи (поля `jobId, stationId, text, voiceId, language, bucket, objectKey, correlationId`) |
| `tts.events` | Stream | результат синтеза (`jobId`, `status=ready|failed`) |
| `bl:access:<jti>`, `bl:refresh:<jti>` | String TTL | отзыв JWT |
| `rl:api:*`, `rl:auth:*`, `rl:login:ip:*`, `rl:login:user:*` | rate-limiter-flexible | ограничение частоты запросов |

## 4. Объектное хранилище

| Префикс | Кто пишет | Пример |
|---|---|---|
| `stations/<station>/playlists/<playlist>/items/<item>.<ext>` | control-plane | аудио трека |
| `stations/<station>/announcements/<job>.<ext>` | control-plane | загруженное оповещение |
| `stations/<station>/tts/<job>.mp3` | внешний TTS-воркер | синтезированное оповещение |
| `music`, `alerts`, `archive` | `minio-init` (только prod compose движка) | бакеты для демо-стека |

Движок кеширует скачанные объекты по SHA256 от `bucket \0 objectKey \0 versionId` → `<hash>.media` в `MEDIA_CACHE_DIR` с LRU-вытеснением по mtime до `MEDIA_CACHE_MAX_BYTES`. Декодированный PCM живёт в `os.TempDir()` и удаляется после использования; лимит кеша на него не распространяется.

## 5. Локальная модель Flutter

SQLite `oncast.db` (version 4): `playlists`, `tracks`, `player_state`, `calendar_assignments`, `radio_stations`, `radio_slots`. Связи и миграции описаны в `05-mobile-frontend.md`. Эта модель **не синхронизируется** с PostgreSQL и не участвует в эфире.

## 6. Сквозной поток данных трека

```mermaid
sequenceDiagram
    participant U as Владелец
    participant CP as control-plane
    participant PG as PostgreSQL
    participant S3 as MinIO
    participant RDS as Redis
    participant RE as radio-engine
    participant IC as Icecast

    U->>CP: POST /stations/:id/playlists/:id/items/upload (multipart)
    CP->>CP: MIME whitelist + ffprobe duration + размер
    CP->>S3: PutObject → versionId
    CP->>PG: PlaylistItem{position, bucket, objectKey, versionId, metadata}
    Note over CP: refillQueue(): окно ≤5 треков, queueRevision++
    CP->>RE: PUT /v1/stations/:id/queue {revision, tracks}
    RE->>RE: Store.Resolve → disk cache → ffmpeg decode → PCM
    RE->>IC: MP3 source stream
    RE->>RDS: XADD track.started / track.finished / queue.low
    CP->>RDS: consume → EngineEvent, runtimeSnapshot
    CP-->>U: runtime (HTTP/WS) с прогрессом из StartedAt
```
