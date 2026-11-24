# Архитектурная документация Oncast

Документация подготовлена на основе анализа исходного кода четырёх проектов в этой рабочей директории: `control-plane`, `radio-engine`, `web-frontend`, `frontend` (Flutter). Все схемы — на Mermaid, файлы можно открывать в GitHub/GitLab, Obsidian, VS Code (Mermaid Preview) или любом Markdown-рендерере с поддержкой Mermaid.

> Требования, сценарии и модели (версия 1.0) находятся в [общем README](../README.md), документе [01-requirements.md](../01-requirements.md) и каталоге [diagrams/](../diagrams/).

## Оглавление

| Файл | Содержание |
|---|---|
| [01-system-context.md](01-system-context.md) | Контекст и контейнеры (C4), границы ответственности, ключевые потоки, порты |
| [02-control-plane.md](02-control-plane.md) | Backend: слои, startup, REST API, RBAC, Prisma-модель, WS, фоновые задачи, интеграция с движком |
| [03-radio-engine.md](03-radio-engine.md) | Аудиоконвейер, event loop станции, Icecast, Redis Streams, кеш, метрики, конфигурация |
| [04-web-frontend.md](04-web-frontend.md) | React SPA: FSD, маршрутизация, Query/Zustand, Orval, auth, WS runtime, аудиоплеер |
| [05-mobile-frontend.md](05-mobile-frontend.md) | Flutter-прототип: SQLite, плеер, Platforms, отсутствие интеграции с backend |
| [06-data-model.md](06-data-model.md) | ER-диаграммы PostgreSQL и SQLite, runtime-модель, Redis-ключи, S3-ключи, поток данных |
| [07-api-contracts.md](07-api-contracts.md) | Публичный API, внутренний command API, события, TTS, WebSocket, аудиопоток |
| [08-deployment.md](08-deployment.md) | Dev/prod топологии, compose, Dockerfile, матрица env, масштабирование, наблюдаемость |
| [09-crosscutting.md](09-crosscutting.md) | Корреляция, RBAC, валидация, конкурентность, логирование, тесты, управление контрактами |
| [10-decisions-and-risks.md](10-decisions-and-risks.md) | Реконструированные ADR, реестр рисков, план доработки P0–P2 |

## Краткая карта системы

```mermaid
flowchart LR
    WEB[web-frontend\nReact SPA] -->|REST + WS| CP[control-plane\nNode/TS + Prisma]
    FL[frontend\nFlutter прототип] -.->|"пока НЕ интегрирован"| CP
    CP -->|"HTTP /v1 (commands)"| RE[radio-engine\nGo + FFmpeg]
    CP --> PG[(PostgreSQL)]
    CP --> RD[(Redis)]
    CP --> S3[(MinIO)]
    RE --> RD
    RE --> S3
    RE --> ICE[(Icecast)]
    ICE --> LIST[Слушатели]
```

## Ключевые факты

1. **`control-plane` — источник истины.** Durable-модель (пользователи, RBAC, станции, плейлисты, расписания) в PostgreSQL; движок получает только окно до 5 треков.
2. **`radio-engine` — stateless.** После рестарта backend заново создаёт станции и применяет очереди (`reconcileOnAirStations`).
3. **Аудио:** MinIO → FFmpeg decode → PCM 48 kHz stereo f32le → Go mixer (crossfade/ducking/limiter) → FFmpeg MP3 → Icecast source.
4. **События:** Redis Stream `radio.events`, дедупликация в `EngineEvent` по `eventId`; backend читает stream и строит runtime для REST/WS.
5. **API:** tsoa генерирует роуты и OpenAPI; web-frontend генерирует клиент через Orval; внутренний API движка — жёсткий JSON с `DisallowUnknownFields`.
6. **Flutter-приложение сейчас автономно:** локальная SQLite-библиотека и плеер файлов с устройства; серверный слой удалён из дерева (есть только в git-истории).

## Как читать

- Для понимания «как всё работает вместе» начните с `01-system-context.md` и `07-api-contracts.md`.
- Для доработки конкретного сервиса — `02`–`05`.
- Для типов и связей — `06-data-model.md`.
- Для эксплуатации — `08-deployment.md`.
- Для приоритизации проблем — `10-decisions-and-risks.md`.

## Обозначения

- ⚠️ — известное расхождение, ограничение или риск.
- ❌ — не работает / не реализовано в текущем коде.
- Пунктирная стрелка на схемах — планируемая или историческая связь, отсутствующая в текущей сборке.
- Пути в тексте указаны относительно корня соответствующего проекта (`control-plane/...`, `radio-engine/...` и т.д.), если не указано иное.

Документация отражает состояние репозиториев на дату анализа (HEAD: `control-plane` `f606a9b`, `radio-engine` `4c8344a`, `web-frontend` `ea98ed4`, `frontend` `1793856`).
