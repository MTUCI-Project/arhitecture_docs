# `radio-engine` — медиа-воркер эфира

> stateless Go-сервис, который превращает медиафайлы из MinIO в непрерывный MP3-поток для Icecast и публикует события эфира в Redis Streams.

## 1. Роль и границы

`radio-engine` **не является источником истины** для станций, плейлистов и пользователей. Durable-состояние хранится в `control-plane`; движок получает лишь короткое runtime-окно: текущий трек и до 5 следующих, команды `play/stop/skip` и очереди оповещений.

```mermaid
flowchart LR
    CP[control-plane\nвладелец состояния] -- HTTP command API\nPUT /v1/stations/:id\nPUT /v1/stations/:id/queue\nPOST .../announcements --> RE[radio-engine\nstateless worker]
    RE -- Redis Stream\nradio.events --> R[(Redis 7)]
    CP -- чтение событий --> R
    RE -- GetObject --> M[(MinIO/S3\nmusic, alerts, archive)]
    RE -- Icecast source\nHTTP PUT /stations/:id.mp3 --> IC[Icecast]
    LIST[Слушатели] -- HTTP audio stream --> IC
    RE -- /metrics --> PROM[Prometheus]
```

Следствия stateless-модели:

- сервис стартует без станций;
- после рестарта `control-plane` обязан повторно создать станции и применить очереди;
- несколько реплик движка могут работать параллельно — выбор станции делает backend;
- весь runtime-состояние станции живёт в памяти процесса.

Источники: `radio-engine/README.md:3,32,133-158,183`, `internal/radio/manager.go:118-173`.

## 2. Стек и структура

- Go **1.25.0**, module `radio_engine`: `go.mod:1-3`.
- Прямые зависимости: `google/uuid` 1.6.0, `minio-go/v7` 7.2.0, `prometheus/client_golang` 1.23.2, `redis/go-redis/v9` 9.21.0.
- Внешние бинарники: `ffmpeg` и `ffprobe` (последний только прописан в конфиге, в коде не используется).
- Образ: multi-stage `golang:1.25-alpine` → `alpine:3.22` + `ffmpeg`, `ca-certificates`: `Dockerfile:1-30`.

```mermaid
flowchart TB
    main[cmd/radio/main.go\nточка входа]
    subgraph internal
      api[api/server.go\nHTTP routes + DTO + auth]
      cfg[config/config.go\nenv -> Config]
      mgr[radio/manager.go\nреестр станций, capacity, readiness]
      st[station/\nstation.go · playback.go · command.go]
      aud[audio/\nffmpeg.go · dsp.go · types.go]
      med[media/\nstore.go · memory.go]
      ev[events/events.go\nPublisher + Dispatcher]
      ice[icecast/source.go\nHTTP PUT source]
      obs[observability/metrics.go]
      pl[playlist/playlist.go\nMediaRef · Track · Transition]
      mp3[mp3stream/streamer.go\nне используется основным пайплайном]
    end
    main --> api
    main --> mgr
    main --> cfg
    main --> obs
    mgr --> st
    st --> aud
    st --> pl
    st --> ev
    st --> ice
    st --> med
```

Тесты: `internal/api/server_test.go`, `internal/radio/manager_test.go`, `internal/station/station_test.go`, `internal/audio/dsp_test.go`, `internal/mp3stream/streamer_test.go`. Нет тестов на `Dispatcher`, `MinIOStore`, `icecast.Source` и полный рендер-цикл.

## 3. Запуск и завершение

```mermaid
sequenceDiagram
    participant OS as SIGINT/SIGTERM
    participant M as main
    participant C as config.Load
    participant D as events.Dispatcher
    participant G as radio.Manager
    participant A as api.Server

    M->>C: env -> Config
    M->>M: slog JSON handler, Metrics, FFmpeg
    M->>M: media.NewMinIOStore (cache dir, ping)
    M->>D: NewDispatcher(Redis, queue=8192) → goroutine
    M->>G: NewManager(store, ffmpeg, publisher, metrics)
    par
        G->>G: Run(ctx): watch ctx.Done()
    and
        A->>A: Run(ctx): ListenAndServe
    end
    OS->>M: cancel runCtx
    M->>A: graceful Shutdown (5 s)
    M->>G: stopAll (SHUTDOWN_TIMEOUT_SECONDS=15)
    G->>D: Close с таймаутом
```

Источник: `cmd/radio/main.go:23-63`, `internal/radio/manager.go:311-328`, `internal/api/server.go:92-102`.

## 4. HTTP API

Базовый префикс `/v1/stations`. gRPC и WebSocket в репозитории отсутствуют.

| Метод и путь | Назначение | Ключевые ответы |
|---|---|---|
| `GET /health/live` | liveness | `204` |
| `GET /health/ready` | MinIO Ping + Redis Ping + capacity | `200` / `503`, `ReadyStatus{ready,capacity,checks}` |
| `GET /metrics` | Prometheus exposition | `promhttp.Handler()` |
| `GET /v1/stations` | список состояний, сортировка по ID | `200`, `[]station.State` |
| `GET /v1/stations/{id}` | состояние станции | `200` / `404 station_not_found` |
| `PUT /v1/stations/{id}` | create или update | `201` / `200`, `429 capacity_exceeded`, `400 invalid_station` |
| `DELETE /v1/stations/{id}` | удалить станцию | `204` / `404` / `500` |
| `PUT /v1/stations/{id}/queue` | заменить очередь | `200`, `400`, `404`, `409 stale_revision` |
| `POST /v1/stations/{id}/announcements` | FIFO оповещений | `202 queued=true`, `200 queued=false` (dedup), `503 queue_full` |
| `POST /v1/stations/{id}/play` | возобновить музыку | `202`, `503`, `500` |
| `POST /v1/stations/{id}/stop` | остановить музыку | `202`, `503`, `500` |
| `POST /v1/stations/{id}/skip` | пропустить трек | `202`, `503`, `500` |

Особенности контракта (`internal/api/server.go:28-56,313-404`):

- авторизация: точное совпадение `Authorization: Bearer $HTTP_BEARER_TOKEN`; пустой токен = auth отключён;
- `X-Request-ID` или `UnixNano`, пробрасывается в `correlationId` событий;
- строгий JSON: `MaxBytesReader` 1 MiB, `DisallowUnknownFields`, ровно один объект;
- ошибки: `{"error":{"code","message","requestId"}}`, для `429` добавляется `capacity:{current,max}`;
- `revision` очереди должен быть **строго больше** текущего; текущий трек не прерывается;
- `commandId` оповещения дедуплицируется в рамках жизни станции.

Источник: `radio-engine/README.md:56-131`, `internal/api/server.go:108-115,338-371`.

## 5. Аудиоконвейер

```mermaid
flowchart LR
    S3[(MinIO)] -->|GetObject + disk cache| F[(файл)]
    F -->|ffmpeg decode\n48 kHz, stereo, f32le| PCM[PCM 20 мс кадры\n960 frames]
    PCM --> MIX[Go mixer\ncrossfade / ducking / EQ / limiter]
    AN[Announcement PCM] --> MIX
    MIX -->|ffmpeg -f f32le\nlibmp3lame 64-320 kbps| MP3[MP3 поток]
    MP3 -->|HTTP PUT source| IC[Icecast mount\n/stations/:id.mp3]
```

Параметры и поведение:

- декод: `ffmpeg -i <file> -vn -sn -dn -ac 2 -ar 48000 -f f32le -acodec pcm_f32le`, результат — временный `PCMAsset`: `internal/audio/ffmpeg.go:38-74`;
- чтение блоками по 960 кадров (20 мс): `internal/audio/ffmpeg.go:76-112`;
- переходы: `cut`, `fade`, `crossfade`; кривые `linear` и `equal_power`; по умолчанию crossfade 2500 мс, максимум 30 000 мс: `internal/playlist/playlist.go:28-73`;
- mixer: общий ducking (attack 180 мс / release 450 мс), опциональный трёхполосный ducking (<250 Гц, >3500 Гц, mid), limiter с порогом −1 дБ и clip `[-1,1]`; профиль обновляется на ходу раз в 20 мс: `internal/audio/dsp.go:21-114`, `internal/station/playback.go:182-189`;
- кодирование — один долгоживущий ffmpeg-процесс на активное source-соединение, stdout копируется goroutine'ой прямо в TCP-соединение Icecast: `internal/audio/ffmpeg.go:122-183`;
- Icecast source реализован вручную: HTTP/1.1 `PUT /mount`, Basic Auth, заголовки `Ice-*`, только `http`, reconnect каждые 3 с: `internal/icecast/source.go:49-112`;
- при отсутствии трека рендер отдаёт нулевой PCM — mount продолжает вещать тишину; `stop` очищает только музыкальную очередь, оповещения микшируются поверх тишины: `internal/station/playback.go:126-153,237-240`.

## 6. Модель станции и конкурентность

```mermaid
stateDiagram-v2
    [*] --> idle: PUT /v1/stations/{id}
    idle --> playing: trackReady + Icecast connected
    playing --> playing: 20 мс такт рендера\nqueue revision / announcements
    playing --> stopped: POST /stop
    stopped --> playing: POST /play
    playing --> playing: POST /skip → track.skipped
    playing --> idle: очередь пуста
    stopped --> [*]: DELETE
    playing --> [*]: DELETE
```

```mermaid
flowchart TB
    subgraph process["Процесс radio"]
      G["Manager.Run\n1 goroutine, RWMutex"]
      S1["Station 1.Run\nevent loop 20 мс"]
      S2["Station 2.Run\nevent loop 20 мс"]
      SN["Station N.Run\nevent loop 20 мс"]
      E["events.Dispatcher\n1 writer, chan 8192"]
      A["http.Server\n1 listener"]
    end
    G --> S1 & S2 & SN
    S1 & S2 & SN --> E
```

- `Manager.stations map[string]*runner` под `sync.RWMutex`, лимит `MAX_STATIONS` (по умолчанию 20).
- Внутри станции — actor-like `select` на `ctx.Done()`, `commands`, `trackReady`, `announcementReady`, `wakeup`, `ticker 20 мс`: `internal/station/playback.go:93-233`. Всё аудиосостояние локально для цикла.
- Ограниченный prefetch: не более одного goroutine на подготовку трека и одного на объявление, каналы ёмкостью 1: `internal/station/playback.go:276-315`.
- Очереди: до 5 следующих треков, FIFO оповещений до 32, буфер команд до 32: `internal/playlist/playlist.go:10`, `internal/station/station.go:103-104,215-234`.
- shutdown: `signal.NotifyContext` → отмена `runCtx` → HTTP (5 с) → `stopAll` с таймаутом 15 с → закрытие dispatcher.

## 7. Данные, кеш и события

### MinIO и локальный кеш

- `MinIOStore`: static credentials V4, `Secure`, `Region`; `Ping = ListBuckets`: `internal/media/store.go:51-173`.
- Ключ кеша: SHA256 от `bucket \0 objectKey \0 versionId`, файл `<hash>.media` в `MEDIA_CACHE_DIR`: `internal/media/store.go:82-91,216-219`.
- Cache hit обновляет mtime (LRU-подобная политика); вытеснение oldest mtime до `MEDIA_CACHE_MAX_BYTES` (5 GiB по умолчанию), только после успешной загрузки.
- Загрузка: `GetObject` + `Stat`, temp-файл `.download-*`, атомарный `rename`, retries=3 с backoff `attempt*200 мс`.
- Single-flight: параллельные запросы на один ключ объединяются через `inflight map[string]*download`: `internal/media/store.go:41-49,93-112`.
- Бакеты `music`, `alerts`, `archive` создаются отдельным контейнером `minio-init` только в prod: `deploy/minio-init.sh:7-10` (в dev-стеке шага нет).

### Redis Streams

```mermaid
flowchart LR
    ST[Station.emit\nsequence++ под mutex] --> P[Publisher.Publish\nнеблокирующий]
    P --> Q[chan 8192]
    Q --> D[Dispatcher goroutine]
    D -->|XADD radio.events\nretry 100 мс → 5 с| R[(Redis Stream)]
    R --> CP[control-plane reader]
```

Envelope: `eventId`, `type`, `stationId`, `instanceId`, `sequence`, `timestamp`, `correlationId`, `payload` (JSON-строка): `internal/events/events.go:19-28`.

Типы событий: `station.created`, `station.deleted`, `station.config_updated`, `station.started`, `station.stopped`, `icecast.connected`, `icecast.disconnected`, `queue.applied`, `queue.low`, `queue.empty`, `track.started`, `track.finished`, `track.skipped`, `track.failed`, `transition.started`, `announcement.queued`, `announcement.started`, `announcement.finished`, `announcement.failed`, `playback.resumed`, `playback.stopped`.

Доставка после попадания в очередь — at-least-once с retry до успеха; дедупликация по `eventId` — на стороне backend (`radio-engine/README.md:145-158`).

### Prometheus-метрики

Namespace `radio_engine`: `stations`, `event_backlog`, `media_failures_total{station_id,stage}`, `track_events_total{station_id,event}`, `announcement_events_total{station_id,event}`, `icecast_reconnects_total{station_id}`, `audio_underruns_total{station_id}`, `ffmpeg_processes`: `internal/observability/metrics.go:9-48`.

## 8. Конфигурация

Источник: `internal/config/config.go:50-134`, `.env.example:1-39`. Бинарник сам не читает `.env` — переменные подставляет Docker Compose через `env_file`.

| Группа | Переменные (default) |
|---|---|
| HTTP | `HTTP_ADDR=:8080`, `HTTP_BEARER_TOKEN=""` (пусто = auth off), `SHUTDOWN_TIMEOUT_SECONDS=15` |
| Инстанс | `INSTANCE_ID=hostname`, `MAX_STATIONS=20` |
| FFmpeg | `FFMPEG_PATH=ffmpeg`, `FFPROBE_PATH=ffprobe` (не используется) |
| Icecast | `ICECAST_URL=http://127.0.0.1:8000`, `ICECAST_SOURCE_USER=source`, `ICECAST_SOURCE_PASSWORD=hackme`, `STATION_DESCRIPTION`, `STATION_GENRE` |
| MinIO | `MINIO_ENDPOINT=127.0.0.1:9000`, `MINIO_ACCESS_KEY/SECRET_KEY=minioadmin`, `MINIO_SECURE=false`, `MINIO_REGION=""`, `MINIO_TIMEOUT_SECONDS=15`, `MINIO_RETRIES=3` |
| Кеш | `MEDIA_CACHE_DIR=/tmp/radio-engine-cache`, `MEDIA_CACHE_MAX_BYTES=5368709120` |
| Redis | `REDIS_ADDR=127.0.0.1:6379`, `REDIS_PASSWORD=""`, `REDIS_DB=0`, `REDIS_STREAM=radio.events`, `REDIS_TIMEOUT_SECONDS=3` |
| Только deploy | `MINIO_ROOT_USER/PASSWORD`, `ICECAST_ADMIN_PASSWORD`, `ICECAST_RELAY_PASSWORD`, `ICECAST_HOSTNAME`, `DOMAIN` |

Некорректные int/bool логируются и заменяются default'ом. Валидации диапазонов на уровне env нет (нормализация значений делает `Config.Normalize` и др.).

## 9. Развёртывание

```mermaid
flowchart TB
    subgraph dev["docker-compose.yml (dev)"]
      direction TB
      I1[icecast :8000] --- R1[radio :8080]
      M1[minio :9000/:9001] --- R1
      RD1[redis :6379] --- R1
    end
    subgraph prod["docker-compose.prod.yml (prod)"]
      direction TB
      N[nginx :80] -->|proxy /, proxy_buffering off| R2[radio]
      MI[minio-init\nсоздаёт music/alerts/archive] --> R2
      M2[minio] --> MI
      RD2[redis] --> R2
      I2[icecast\nвнутренняя сеть] --> R2
    end
```

- dev: четыре сервиса, порты на хосте 8000/9000/9001/6379/8080, volume `radio-cache`, `minio-data`, `restart: unless-stopped`, healthcheck’ов нет.
- prod: шесть сервисов; `minio-init` (`restart: "no"`) ждёт healthcheck MinIO; `radio` ждёт `minio-init: service_completed_successfully` и `redis: service_healthy`; healthcheck `wget /health/ready | grep '"ready":true'` (18 попыток); nginx ждёт `radio: service_healthy`.
- `deploy/nginx.conf.template`: `client_max_body_size 32m`, `proxy_pass http://radio:8080`, HTTP/1.1, `X-Real-IP`/`X-Forwarded-*`, таймауты 60 с, `proxy_buffering off`.
- **Важно:** в prod Icecast не проброшен наружу и не проксируется nginx — для слушателей нужен отдельный ingress/маршрут к `:8000`.

## 10. Известные ограничения и технический долг

1. `.env` с dev-секретами (`admin/admin123`, `hackme`) отслеживается git'ом, хотя указан в `.gitignore`.
2. Первая и вторая части `README.md` дублируют друг друга; часть ссылок ведёт на отсутствующие в рабочей директории `start-dev.sh` / `docker-compose.dev.yml`.
3. При переполнении очереди событий (8192) `Publish` возвращает `ErrQueueFull`, но `Manager`/`Station` игнорируют ошибку, а `sequence` всё равно растёт — возможны разрывы в потоке событий.
4. Redis Stream пишется без `MAXLEN` и без consumer group со стороны движка — поток растёт неограниченно.
5. Возможны дубликаты `announcement.failed` за один инцидент (`internal/station/playback.go:168-173,428-436`) и комбинация `announcement.failed` + `announcement.finished` (`:203-207,227-232`).
6. `seenCommands` (dedup `commandId`) не очищается в течение жизни станции: `internal/station/station.go:100,219`.
7. `DeleteStation` ждёт `<-r.done` без таймаута; у Icecast-соединения нет write deadline — риск зависания: `internal/radio/manager.go:213-224`, `internal/icecast/source.go:61-86`.
8. `/health/ready` не проверяет Icecast и возвращает `ready:false` при `current >= max` (capacity как признак неготовности).
9. Метрика `event_backlog` обновляется только при обращении к `/health/ready`.
10. Ключ кеша не учитывает ETag, поэтому изменения объекта без смены `versionId` не инвалидируют кеш; вытеснение не запускается на старте процесса.
11. Декодированный PCM пишется в `os.TempDir()`, а не в `MEDIA_CACHE_DIR` — лимит кеша на него не распространяется; при аварийном завершении возможны остатки `radio-pcm-*.f32`.
12. Медиа пере-decode’ится при каждой подготовке трека; кешируется только скачивание исходника.
13. Icecast-метаданные применяются только при новом source-соединении: `Source.Update` не переоткрывает активный HTTP PUT.
14. Строгий JSON (`DisallowUnknownFields`) означает несовместимость с любыми лишними полями в запросах — контракт нужно синхронизировать с control-plane.
15. `internal/mp3stream`, `FFPROBE_PATH`, метрика `audio_underruns_total` — неиспользуемый код/конфиг.
16. Образы `moul/icecast`, `minio/minio`, `minio/mc` без явных тегов — нестабильная воспроизводимость.
17. Единственное версионирование API — префикс `/v1`; OpenAPI/Swagger отсутствует.
