# Сквозные механизмы и качество

## 1. Идентификация и корреляция

| Уровень | Механизм |
|---|---|
| HTTP control-plane | `x-request-id` (≤100 символов) или `randomUUID()`, заголовок в ответе |
| HTTP radio-engine | `X-Request-ID` или `UnixNano`, заголовок в ответе и в контексте |
| События движка | `correlationId` из body/request ID + `eventId` + `sequence` |
| WS runtime | `hello`/`runtime`/`station.error` привязаны к `stationId` |
| БД | `EngineEvent.correlationId`, `eventId` (unique), `lastEngineEventId` у станции |

На практике сквозная трассировка есть только внутри пары «HTTP-запрос → событие движка → EngineEvent»; между сервисами нет единого trace-id (OpenTelemetry/Jaeger отсутствуют).

## 2. Авторизация и RBAC

```mermaid
flowchart TB
    subgraph CP["control-plane — источник истины"]
      P[28 Permission keys\nadmin / moderator / user]
      J[JWT access 900 s + refresh 30 дней\njti → Redis blacklist]
      O[ensureStationOwner /\nensurePlaylistOwner]
      R[Rate limits: 120/60 general,\n20/60 login IP, 10/60 login email]
    end
    subgraph WEB["web-frontend — duplicate UI фильтр"]
      W[hasPermission / hasPermissions\nadmin → true, banned → false]
      GR[ProtectedRoute: /login, /forbidden]
    end
    subgraph RE["radio-engine — внутренний токен"]
      T[HTTP_BEARER_TOKEN\nпусто = auth off]
    end
    WEB -->|"Cookie + Bearer (dev)"| CP
    CP -->|"Bearer RADIO_ENGINE_TOKEN"| RE
```

- Права загружаются из БД: `User → RoleAssignment → Role → RolePermission → Permission`. `admin` имеет все права, `moderator` — read/moderation, `user` — базовые; роль `user` создаётся даже без seed при регистрации.
- Отзыв JWT — через Redis `bl:access:<jti>`/`bl:refresh:<jti>` до `exp`. Заблокированный пользователь не может войти, но уже выданный токен формально продолжает работать (guard `requireNotBanned` не вызывается).
- UI-права в web-frontend дублируют backend, но не заменяют их; расхождения есть (см. `04-web-frontend.md`, раздел 10).
- Внутренний API движка защищён одним статическим bearer-токеном; при пустом конфиге авторизация отключена — для прода токен обязателен.

## 3. Валидация и обработка ошибок

| Слой | Механизм | Особенность |
|---|---|---|
| control-plane, HTTP | tsoa `ValidateError` + zod-схемы | 400 `VALIDATION_ERROR` с `details.fields/issues` |
| control-plane, домен | проверки порядка, расписания, лимита станций | коды `INVALID_ITEM_ORDER`, `INVALID_SCHEDULE`, `STATION_LIMIT_EXCEEDED`, `NO_ACTIVE_PLAYLIST` |
| radio-engine, HTTP | `DisallowUnknownFields`, 1 MiB, один JSON-объект | 400 `invalid_json` при любом лишнем поле в `tracks[]` |
| radio-engine, домен | `Normalize()` на границе: Config, OutputConfig, Transition, Track, AnnouncementProfile | битрейт 64–320, переход ≤30 с и т.д. |
| Медиа | MIME whitelist + ffprobe + размер (control-plane) | без проверки magic bytes |
| Flutter | Form + regex для email/пароля | данные не отправляются (прототип) |

Единый envelope ошибки API: `{"error":{code,message,details,requestId}}`. Маппинг Prisma: `P2002/P2003` → 409, `P2025` → 404, прочие → 400.

## 4. Конкурентность и фоновые задачи

```mermaid
flowchart TB
    subgraph R[radio-engine процесс]
      A[main: 2 goroutine + канал ошибок]
      B[Manager: RWMutex, ≤20 станций]
      C[Station i: event loop 20 мс\ncommands/tracks/announcements/ticker]
      D[Prefetch: ≤1 decode track + ≤1 announcement]
      E[FFmpeg encoder: 1 процесс на source\n+ goroutine io.Copy → Icecast]
      F[Dispatcher: 1 writer, chan 8192, retry backoff]
    end
    subgraph CP[control-plane процесс]
      G[HTTP request handlers async]
      H[Consumer radio.events: XREAD BLOCK 5000]
      I[Consumer tts.events: XREAD BLOCK 5000]
      J[WS push: setInterval 1000 на клиента]
      K[reconcile schedules: setInterval 60000 unref]
    end
    A --> B --> C --> D & E & F
    G --> H & I & J & K
```

- Для блокирующих `XREAD` в control-plane создаются отдельные ioredis-клиенты (`maxRetriesPerRequest: null`), чтобы не блокировать HTTP-команды.
- Consumer groups не используются;StartTime смещается на `0-0` при каждом запуске.
- Движок: one actor-loop на станцию; всё аудиосостояние локально; prefetch ограничен; загрузки в MinIO дедуплицируются через `inflight` (single-flight).
- Graceful shutdown описан в `08-deployment.md`, раздел 5.

## 5. Логирование и метрики

- `radio-engine`: slog JSON в stdout, request/correlation ID, Prometheus-метрики с namespace `radio_engine`.
- `control-plane`: pino с ротацией gzip и redaction (`authorization`, `cookie`, `set-cookie`), уровни по статусу ответа; `/health`, `/db/ping`, `/storage/ping`, `/redis/ping`.
- `web-frontend`: sonner-toasts, обработка `unhandledrejection` и `oncast:session-expired`; нет APM.
- `frontend` (Flutter): нет логирования и телеметрии.

## 6. Тестирование

| Проект | Тесты | Покрытие/команды |
|---|---|---|
| control-plane | 26 файлов в `src/tests`: domain, http, integration (supertest + моки), middlewares, storage | vitest + coverage v8; `npm test`, `npm run test:cov`; исключены generated/config/dist |
| radio-engine | 5 файлов: api lifecycle/capacity/auth, manager, station revision/dedup, DSP, mp3 pacer | `go test`; нет тестов Dispatcher, MinIOStore, icecast.Source и полного render-цикла |
| web-frontend | **отсутствуют** | есть только `typecheck` и `lint --max-warnings=0` |
| frontend (Flutter) | шаблон `widget_test.dart`, ссылается на несуществующий `MyApp` | реальных тестов нет |

Отдельно стоит тест совместимости контракта `src/tests/domain/engine.client.test.ts:5-42` — он защищает от появления лишнего top-level `durationMs`.

## 7. Управление контрактами

```mermaid
flowchart LR
    T[control-plane tsoa-контроллеры] -->|tsoa spec| S[src/generated/swagger.json]
    S -->|копия в web-frontend/openapi/swagger.json| O[orval --config orval.config.ts]
    O --> G[src/shared/api/generated/\n93 файла]
    G --> W[ручные Query-обёртки\nentities/*/api/*.queries.ts]
    T -.->|"fan-out контракт вручную"| E[control-plane/docs/*.md]
    E -.->|"сверка вручную"| R[radio-engine/internal/api DTO]
```

Синхронизация спецификации между backend и web-frontend — **ручная** (копия `swagger.json` в репозитории фронтенда). Документация engine-contract тоже ведётся вручную и уже расходится с кодом (mount без `.mp3`, неописанные `GET`/`DELETE`). Это главный источник potencial-несовместимости.

## 8. Технический долг (сводка по проектам)

| Проект | Ключевое |
|---|---|
| control-plane | нет production-deploy конфигурации; CORS hardcode; banned-token дыра; WS без inbound/ping и с опросом на клиента; media.failure не попадает в snapshot; package.json аномалия |
| radio-engine | события теряются при переполнении буфера 8192; Stream без MAXLEN; дубли announcement.failed; seenCommands растёт; delete без таймаута; сырой Icecast без write deadline; мёртвый код (mp3stream, ffprobe, underrun metric); .env в git |
| web-frontend | фиктивный роут `/dashboard`; токены в localStorage + JWT в WS query; TTS-кнопка-заглушка; мёртвый `playlist-manager-old`; нет тестов/CI; расхождение guard и меню |
| frontend (Flutter) | автономный прототип без backend; фиктивная auth; `main copy 2.dart` и пустые файлы ломают analyze; шаблонный тест; platform-конфиги шаблонные; десктоп без sqflite |

Детальные списки — в файлах `02`–`05`, разделы «Известные ограничения».
