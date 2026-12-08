# Архитектура изменения CR-1

**Версия:** 1.0  
**Запрос:** [CR-1. Подключить TTS-объявление к веб-панели](02-validation.md#cr-1-подключить-tts-объявление-к-веб-панели)  
**Связанные требования:** FR-7, US-7  
**Контракт:** [POST /stations/{id}/announcements/tts](interface-contract.md)  
**Базовая версия:** `control-plane` `f606a9b`, `web-frontend` `ea98ed4`.

## 1. Схема задействованных компонентов

```mermaid
flowchart LR
    subgraph WEB["web-frontend (React SPA)"]
        UI["AnnouncementsPreview<br/>widgets/announcements-preview/announcements-preview.tsx"]
        MUT["useCreateTtsAnnouncementMutation<br/>entities/station/api/station.queries.ts"]
        JOBQ["useAnnouncementJobQuery<br/>entities/station/api/station.queries.ts"]
        GEN["Orval generated client<br/>shared/api/generated/**"]
    end

    subgraph CP["control-plane (Node/TS)"]
        CTRL["RadioController.createTtsAnnouncement<br/>http/controllers/radio.controller.ts:389-407"]
        SCHEMA["createTtsAnnouncementSchema<br/>http/schemas/radio.schemas.ts:96-100"]
        SVC["createTtsAnnouncement<br/>domain/radio/announcement.service.ts:35-75"]
        CONSUMER["tts.events consumer<br/>markTtsReady / markTtsFailed<br/>announcement.service.ts:100-140"]
        ENGINE["radioEngine.addAnnouncement<br/>domain/radio/engine.client.ts"]
    end

    PG[("PostgreSQL<br/>AnnouncementJob")]
    RDS[("Redis Streams<br/>tts.requests · tts.events")]
    TTS["Внешний TTS-воркер"]
    S3[("MinIO / S3<br/>MP3 объявления")]
    RE["radio-engine<br/>POST /v1/stations/:id/announcements"]

    UI -->|"submit text, voiceId, title"| MUT
    MUT --> GEN
    GEN -->|"POST /stations/:id/announcements/tts"| CTRL
    CTRL --> SCHEMA
    CTRL --> SVC
    SVC -->|"INSERT status=generating"| PG
    SVC -->|"XADD tts.requests"| RDS
    TTS -->|"XREAD tts.requests"| RDS
    TTS -->|"PutObject MP3"| S3
    TTS -->|"XADD tts.events ready/failed"| RDS
    CONSUMER -->|"XREADGROUP tts.events"| RDS
    CONSUMER -->|"UPDATE status=ready/failed"| PG
    CONSUMER --> ENGINE
    ENGINE -->|"POST commandId=tts:jobId"| RE
    UI --> JOBQ
    JOBQ -->|"GET /announcements/:id"| GEN

    classDef changed fill:#fff3e0,stroke:#b45309,stroke-width:2px,color:#102a53;
    classDef existing fill:#eef4ff,stroke:#3367d6,color:#102a53;
    classDef external fill:#f3f4f6,stroke:#555,color:#102a53;
    class UI,MUT changed;
    class JOBQ,GEN,CTRL,SCHEMA,SVC,CONSUMER,ENGINE existing;
    class PG,RDS,S3,RE,TTS external;
```

## 2. Компоненты и реальные точки кода

| Компонент | Файл/функция | Роль в CR-1 | Изменения |
|---|---|---|---|
| Форма объявления | `web-frontend/src/widgets/announcements-preview/announcements-preview.tsx` | Ввод текста, голоса, заголовка; отображение статуса | **Нужны:** включить поля, submit, состояния loading/error/success |
| Mutation | `web-frontend/src/entities/station/api/station.queries.ts` | Вызов API создания TTS | **Нужна:** новая mutation по образцу `useCreateAudioAnnouncementMutation` |
| Запрос статуса | `web-frontend/src/entities/station/api/station.queries.ts` (`useAnnouncementJobQuery`) | Опрос `GET /announcements/{id}` каждые 5 с до `ready/sent/failed` | Уже есть |
| Сгенерированный клиент | `web-frontend/src/shared/api/generated/**` | HTTP-вызов по OpenAPI | Только регенерация `npm run api:generate`, вручную не править |
| HTTP endpoint | `control-plane/src/http/controllers/radio.controller.ts:389-407` | Принимает запрос, проверяет RBAC и валидирует body | Не требуется |
| Валидация | `control-plane/src/http/schemas/radio.schemas.ts:96-100` | `text` 1–2000, `voiceId` 1–120, `title` ≤200 | Не требуется |
| Бизнес-логика | `control-plane/src/domain/radio/announcement.service.ts:35-75` | Создаёт `AnnouncementJob`, пишет в `tts.requests` | Не требуется |
| Consumer TTS | `control-plane/src/domain/radio/announcement.service.ts:100-140` | Обновляет job и отправляет в движок | Не требуется |
| Движок | `control-plane/src/domain/radio/engine.client.ts` → `radio-engine` | Проигрывает объявление поверх музыки | Не требуется |

## 3. Границы изменения

Изменение затрагивает **только веб-панель**: форму и слой доступа к данным. Контракт API, схема БД, TTS-воркер, MinIO и аудиоконвейер `radio-engine` остаются прежними. Поэтому в [02-validation.md](02-validation.md) способ A выбран как минимальный по риску.

## 4. Связь с другими моделями

- Контекст и контейнеры системы: [architecture/01-system-context.md](architecture/01-system-context.md).
- TTS-поток backend: [architecture/02-control-plane.md](architecture/02-control-plane.md) и [architecture/07-api-contracts.md](architecture/07-api-contracts.md).
- Жизненный цикл `Announcement`: `docs/diagrams/state-announcement.mmd`.
- Проверки изменения: [04-testing.md](04-testing.md).
