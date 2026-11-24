# API и контракты взаимодействия

В системе три типа интерфейсов:

1. **Публичный API control-plane** — для `web-frontend` и внешних клиентов; спецификация генерируется tsoa из контроллеров.
2. **Внутренний command API radio-engine** — только для control-plane; версионирован префиксом `/v1`, OpenAPI отсутствует.
3. **Событийные контракты** — Redis Streams (`radio.events`, `tts.requests`, `tts.events`) и WebSocket runtime.

## 1. Публичный API control-plane

Базовый URL: `http://localhost:3000` (dev), `servers: ['/']` в OpenAPI. Спецификация: `control-plane/src/generated/swagger.json`; документация: `control-plane/docs/api.md:9-134`, `README.md:113-211`.

```mermaid
flowchart LR
    C[Клиент] -->|"Cookie accessToken (httpOnly)\nили Bearer — только не в prod"| A[control-plane :3000]
    A -->|"tsoa ValidateError → 400\nApiError → status/code\nP2002 → 409, P2025 → 404"| E[ErrorEnvelopeDTO]
    A --> P["Публичные: /public/stations/:slug\n/health, /db/ping, /storage/ping, /redis/ping"]
    A --> O["Владелец: /stations, /playlists, /queue,\n/library, /announcements, /schedule/daily"]
    A --> D["Админ: /admin/users|roles|permissions|stations|engine-events"]
```

### Группы эндпоинтов

| Группа | Примеры | Права |
|---|---|---|
| Auth | `POST /auth/register|login|refresh|logout` (`?tokens=body` для небраузерных) | public / refresh cookie |
| Users | `GET /users/me`, `GET /users/:id` | `auth.load_permissions`, `optionalCookieAuth` |
| Radio, публичные | `GET /public/stations/:slug`, `.../runtime`, `.../current-track` | — |
| Radio, владелец | `GET/POST /stations`, `GET/PATCH/DELETE /stations/:id`, `/dashboard`, `/runtime`, `/current-track`, `POST /start|stop|skip`, `/active-playlist`, `/schedule/daily`, `/playlists`, `/playlists/:id/items/upload|reorder`, `/announcements/audio|tts`, `GET /announcements/:id` | `stations.*`, `runtime.read`, `playlists.*`, `schedules.manage`, `announcements.manage` |
| Queue | `GET /stations/:stationId/queue`, `PATCH /queue/reorder`, `POST /queue/next|shuffle`, `DELETE /queue/items/:itemId` | `queue.read`, `queue.manage` |
| Library | `GET /library/tracks`, `GET/PATCH/DELETE /library/tracks/:id` | `library.read`, `library.manage` |
| Admin | `/admin/users*`, `/admin/roles`, `/admin/permissions`, `/admin/stations*`, `/admin/engine-events` | `users.*`, `roles.*`, `permissions.read`, `stations.read_all|manage_all`, `engine_events.read_all` |
| Health | `GET /health`, `/db/ping`, `/storage/ping`, `/redis/ping` | — |

Всего 63 маршрута в `src/generated/routes.ts`, 52 операции в открытой спецификации фронтенда (`web-frontend/openapi/swagger.json`), 60 схем.

### Единый формат ошибки

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "...",
    "details": {},
    "requestId": "uuid"
  }
}
```

Маппинг ошибок описан в `02-control-plane.md`, раздел 4. Клиент получает `x-request-id` в ответе (`requestIdMiddleware`).

### Авторизация

- Cookies `accessToken` (900 с) и `refreshToken` (30 дней): `httpOnly`, `secure` только в production, `sameSite=lax`, `path=/`.
- Payload JWT: `{sub, jti, iat, exp}`; отзыв через Redis `bl:<type>:<jti>` до `exp`.
- Refresh ротирует обе пары и отзывает старый refresh `jti`.
- Для мобильных/небраузерных клиентов: `?tokens=body` или заголовок `X-Client-Type: mobile|bearer`; Bearer-fallback отключён в production (`src/http/tsoa/authentication.ts:71-144`).
- Ownership: `ensureStationOwner()` и `ensurePlaylistOwner()` в `src/domain/radio/station.shared.ts:106-127`.
- Rate limits: general 120/60 s, auth 120/60 s по IP, login 20/60 s по IP и 10/60 s по email.

## 2. Внутренний API radio-engine

Базовый URL: `http://127.0.0.1:8080` (`RADIO_ENGINE_URL` в control-plane). Авторизация: `Authorization: Bearer <RADIO_ENGINE_TOKEN>`; пустой токен в конфиге движка отключает проверку.

| Метод и путь | Назначение | Ответы |
|---|---|---|
| `GET /health/live` | liveness | `204` |
| `GET /health/ready` | MinIO/Redis/capacity | `200`/`503`, `{ready, capacity, checks}` |
| `GET /metrics` | Prometheus | text |
| `GET /v1/stations` | список состояний | `200`, `[]State` |
| `GET /v1/stations/{id}` | состояние станции | `200`/`404` |
| `PUT /v1/stations/{id}` | создать/обновить | `201`/`200`, `400`, `429` |
| `DELETE /v1/stations/{id}` | удалить | `204`/`404`/`500` |
| `PUT /v1/stations/{id}/queue` | заменить очередь | `200`, `400`, `404`, `409 stale_revision` |
| `POST /v1/stations/{id}/announcements` | добавить оповещение | `202`, `200` (dedup), `503`, `400` |
| `POST /v1/stations/{id}/play|stop|skip` | команды | `202`, `503`, `500`, `404` |

Формат ошибки: `{"error":{"code","message","requestId"}}`; при `429` — дополнительно `capacity:{current,max}`.

### Строгий JSON-контракт

Движок использует `DisallowUnknownFields`, лимит 1 MiB и требует ровно один JSON-объект (`internal/api/server.go:353-371`). Любые лишние поля в `tracks[]` приводят к `400 invalid_json`.

Разрешённый payload трека (формируется `toEngineTrackPayload()`, `control-plane/src/domain/radio/engine.client.ts:9-41`):

```json
{
  "itemId": "uuid",
  "media": {"bucket": "...", "objectKey": "...", "versionId": "..."},
  "title": "...",
  "artist": "...",
  "metadata": {"durationMs": "180000"},
  "transitionIn": {"type": "crossfade", "durationMs": 2500}
}
```

❌ Нельзя отправлять top-level `durationMs` — он должен быть строкой в `metadata`. Это зафиксировано тестом `src/tests/domain/engine.client.test.ts:5-42`.

### Upsert станции

Отправляются: `name`, `description`, `genre`, `public`, `mount`, `transitionDefaults`, `announcementProfile`, `output.bitrateKbps`. Mount формируется как `/stations/{id}.mp3`, stream URL — `${PUBLIC_STREAM_BASE_URL}/stations/{id}.mp3`.

### Очередь и идемпотентность

```mermaid
sequenceDiagram
    participant CP as control-plane
    participant RE as radio-engine
    participant ST as Station event loop

    CP->>RE: PUT /queue {revision: N+1, tracks: ≤5}
    RE->>RE: revision > current ? → else 409
    RE->>ST: pending = tracks (текущий трек НЕ прерывается)
    ST->>ST: track.finished → взять следующий из pending
    ST-->>CP: XADD queue.low → refill → PUT /queue {revision: N+2}
    CP->>RE: POST /announcements {commandId: "audio:<jobId>"}
    RE->>RE: seenCommands.contains? → 200 queued=false иначе 202 queued=true
```

## 3. События `radio-engine` → `control-plane`

Envelope: `eventId`, `type`, `stationId`, `instanceId`, `sequence`, `timestamp`, `correlationId`, `payload`.

| Тип | Действие backend |
|---|---|
| `track.started`, `track.playing` | `state=playing`, current track; `durationMs` из payload/track/metadata/БД |
| `track.finished` | current → previous, current=null, refill |
| `queue.low` | только refill и `queueLength`, текущий трек сохраняется |
| `queue.updated` | queue hints для runtime |
| `station.started` | `state=playing` без создания current |
| `station.stopped` | `state=stopped`, current=null |
| `media.failure` | current=null, frontend-visible ошибка (санитайзинг), refill |
| `station.created/deleted/config_updated`, `icecast.connected/disconnected`, `track.skipped/failed`, `transition.started`, `announcement.*`, `playback.*` | публикуются движком; в documenting backend-обработчика только часть (см. `docs/radio-engine-events.md`) |

Два consumer-а в backend: background (`XREAD BLOCK 5000 COUNT 10`) и runtime reader (`XREVRANGE COUNT ≤250`). Источник для `StationRuntimeDTO`: `source = redis | snapshot | none`.

## 4. TTS-контракт

```mermaid
sequenceDiagram
    participant UI as web-frontend
    participant CP as control-plane
    participant PG as PostgreSQL
    participant RDS as Redis
    participant TTS as Внешний TTS-воркер
    participant RE as radio-engine

    UI->>CP: POST /stations/:id/announcements/tts {text, voiceId}
    CP->>PG: AnnouncementJob{kind: tts, status: generating, language: ru-RU}
    CP->>RDS: XADD tts.requests {jobId, stationId, text, voiceId, language, bucket, objectKey, correlationId}
    TTS->>RDS: PutObject + XADD tts.events {jobId, status: ready|failed}
    CP->>RDS: XREAD tts.events → markTtsReady / markTtsFailed
    CP->>RE: POST /announcements {commandId: "tts:<jobId>", metadata.announcementJobId}
    RE-->>CP: 202 queued
    CP->>PG: status = sent
```

Для загруженного аудио шаг TTS пропускается: `kind=uploaded_audio`, `status=ready`, сразу отправка в engine (`audio:<jobId>`).

## 5. WebSocket runtime

| Канал | URL | Авторизация |
|---|---|---|
| Приватный | `ws://host:3000/ws/stations/:id/runtime?token=<accessToken>` | токен из query или cookie, право `runtime.read` + owner |
| Публичный | `ws://host:3000/ws/public/stations/:slug/runtime` | только `isPublic` |

Сервер отправляет:

| Тип | Когда | payload |
|---|---|---|
| `hello` | сразу после handshake | `{stationId, public}` |
| `runtime` | раз в 1 с (опрос `loadRuntime()`) | `{stationId, data: StationRuntimeDTO}` |
| `station.error` | при новой frontend-visible ошибке | `{stationId, error}` с полями `code`, `message`, `itemId`, `occurredAt` |

Входящие команды не поддерживаются. Клиент (web-frontend) дедуплицирует ошибки по `code:message:itemId:occurredAt`, делает reconnect с задержками 1/2/5/10 с и обновляет JWT до истечения (`exp < 30 с`). WS-каналы **не описаны** в OpenAPI — путь зашит в `features/runtime/lib/runtime-ws.ts`.

## 6. Контракт аудиопотока

- Источник: Icecast mount `/stations/{stationId}.mp3`, доступен по `PUBLIC_STREAM_BASE_URL`.
- Формат: MP3, CBR 64–320 kbps (default 192), PCM-ядро 48 kHz stereo f32le, `libmp3lame`, Xing header отключён.
- web-frontend использует `<audio>` с прямым URL и добавляет `oncast_live=<Date.now()>`; при паузе вызывает `removeAttribute('src') + load()` для разрыва соединения.
- Прогресс трека — из runtime backend (`elapsedMs`, `durationMs`, `progress`), а не из `HTMLAudioElement.currentTime`.
- В prod-compose Icecast не проброшен наружу и не проксируется nginx — нужен отдельный ingress (см. `08-deployment.md`).
