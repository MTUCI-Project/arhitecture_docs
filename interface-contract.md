# Контракт программного интерфейса

**Версия:** 1.0  
**Операция:** `POST /stations/{id}/announcements/tts`  
**Связанные элементы ЛР2:** [FR-7](01-requirements.md#2-требования-к-функционалу-fr), [US-7](01-requirements.md#us-7--размещение-объявления-fr-7)  
**Тип интерфейса:** HTTP JSON API (`control-plane`)  
**Реализация:** [`radio.controller.ts:389-407`](../control-plane/src/http/controllers/radio.controller.ts#L389-L407), [`announcement.service.ts:35-75`](../control-plane/src/domain/radio/announcement.service.ts#L35-L75), [`radio.schemas.ts:96-100`](../control-plane/src/http/schemas/radio.schemas.ts#L96-L100)

## 1. Назначение и связь со сценарием

Операция ставит в очередь генерацию голосового объявления (TTS) для станции. Владелец станции вводит текст и идентификатор голоса; `control-plane` создаёт задание `AnnouncementJob` со статусом `generating`, сохраняет его в PostgreSQL и публикует запрос в Redis Stream `tts.requests`. Внешний TTS-воркер синтезирует MP3, кладёт его в MinIO и публикует результат в `tts.events`; после этого `control-plane` отправляет объявление в `radio-engine`.

Операция иллюстрирует шаг 2–4 сценария **US-7**: «загружаю/ввожу объявление → подтверждаю → получаю объявление в эфире». В текущей версии backend операции реализован, а кнопка TTS в веб-панели отключена (см. `docs/02-validation.md`, CR-1).

## 2. Кто вызывает и как

| Параметр | Значение |
|---|---|
| Вызывающая сторона | `web-frontend` (владелец станции) или другой клиент с правом `announcements.manage` |
| Аутентификация | httpOnly cookie `accessToken` (или `Authorization: Bearer <accessToken>`) |
| Авторизация | permission `announcements.manage` + проверка владельца станции |
| Базовый URL | `http://localhost:3000` в dev, same-origin `/` в production |
| Метод и путь | `POST /stations/{id}/announcements/tts` |
| Content-Type | `application/json` |

## 3. Входные данные

### Path-параметр

| Имя | Тип | Обязательность | Ограничения | Описание |
|---|---|---|---|---|
| `id` | string (UUID) | да | существующая неудалённая станция владельца | ID станции |

### Body

| Имя | Тип | Обязательность | Ограничения | Описание |
|---|---|---|---|---|
| `text` | string | да | после `trim` — от 1 до 2000 символов | Текст объявления |
| `voiceId` | string | да | после `trim` — от 1 до 120 символов | Идентификатор голоса TTS |
| `title` | string | нет | после `trim` до 200 символов | Название задания для панели |

Валидация выполняется схемой `createTtsAnnouncementSchema` (Zod). Лишние поля не описаны в DTO и не должны передаваться клиентом.

### Условия вызова

1. Пользователь аутентифицирован, и у него есть `announcements.manage`.
2. Станция `id` принадлежит пользователю и не удалена; иначе `404 STATION_NOT_FOUND`.
3. Сервисы PostgreSQL и Redis доступны; при недоступности TTS-воркера задание остаётся в `generating` до появления события или ошибки.

## 4. Результат успешного вызова

**HTTP 202 Accepted**, `Content-Type: application/json`, тело — `AnnouncementJobDTO`.

| Поле | Тип | Значение в успешном ответе |
|---|---|---|
| `id` | string (UUID) | ID созданного задания |
| `stationId` | string (UUID) | ID станции из пути |
| `kind` | `"tts"` | Тип объявления |
| `status` | `"generating"` | Задание ожидает TTS |
| `autoplay` | boolean | `true` (default Prisma) |
| `title` | string \| null | Переданный `title` или `null` |
| `text` | string | Нормализованный текст |
| `voiceId` | string | Нормализованный голос |
| `language` | string | `"ru-RU"` |
| `bucket` | string | Бакет MinIO для будущего MP3 |
| `objectKey` | string | `stations/{stationId}/tts/{jobId}.mp3` |
| `versionId` | string \| null | `null` до загрузки файла |
| `mimeType` | string \| null | `null` до загрузки файла |
| `sizeBytes` | number \| null | `null` до загрузки файла |
| `durationMs` | number \| null | `null` до загрузки файла |
| `errorCode` | string \| null | `null` |
| `errorMessage` | string \| null | `null` |
| `sentAt` | string (ISO 8601) \| null | `null` до отправки в движок |
| `createdAt` | string (ISO 8601) | Время создания |
| `updatedAt` | string (ISO 8601) | Время последнего изменения |

## 5. Поведение при характерной ошибке

**HTTP 400 Bad Request** — пустой `text` (или строка только из пробелов), `voiceId` пустой, либо `text` длиннее 2000 символов. Формат ошибки единый (`ErrorEnvelopeDTO`):

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Invalid request",
    "details": {
      "issues": [
        {
          "code": "too_small",
          "minimum": 1,
          "type": "string",
          "message": "String must contain at least 1 character(s)",
          "path": ["text"]
        }
      ]
    },
    "requestId": "req_01J8Z3K4M5N6P7Q8R9S0T1U2V3"
  }
}
```

При ошибке задание **не создаётся**, запись в `tts.requests` **не выполняется**, команда в `radio-engine` **не отправляется**.

Другие ошибки: `401 UNAUTHORIZED` (нет/истёк токен), `403 FORBIDDEN` (нет `announcements.manage`), `404 STATION_NOT_FOUND` (станция не найдена или чужая), `404 NOT_FOUND` для неизвестного маршрута.

## 6. Примеры вызовов

### 6.1 Успешный вызов

```bash
curl -i -X POST \
  'http://localhost:3000/stations/11111111-1111-1111-1111-111111111111/announcements/tts' \
  -H 'Content-Type: application/json' \
  -H 'Cookie: accessToken=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.example' \
  -d '{
    "text": "  Уважаемые слушатели, через 10 минут начнётся прямой эфир.  ",
    "voiceId": "ru-RU-neutral",
    "title": "Анонс эфира"
  }'
```

Ожидаемый ответ:

```http
HTTP/1.1 202 Accepted
Content-Type: application/json

{
  "id": "22222222-2222-2222-2222-222222222222",
  "stationId": "11111111-1111-1111-1111-111111111111",
  "kind": "tts",
  "status": "generating",
  "autoplay": true,
  "title": "Анонс эфира",
  "text": "Уважаемые слушатели, через 10 минут начнётся прямой эфир.",
  "voiceId": "ru-RU-neutral",
  "language": "ru-RU",
  "bucket": "oncast-media",
  "objectKey": "stations/11111111-1111-1111-1111-111111111111/tts/22222222-2222-2222-2222-222222222222.mp3",
  "versionId": null,
  "mimeType": null,
  "sizeBytes": null,
  "durationMs": null,
  "errorCode": null,
  "errorMessage": null,
  "sentAt": null,
  "createdAt": "2026-12-08T12:00:00.000Z",
  "updatedAt": "2026-12-08T12:00:00.000Z"
}
```

### 6.2 Вызов с ошибкой валидации

```bash
curl -i -X POST \
  'http://localhost:3000/stations/11111111-1111-1111-1111-111111111111/announcements/tts' \
  -H 'Content-Type: application/json' \
  -H 'Cookie: accessToken=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.example' \
  -d '{"text":"   ","voiceId":"ru-RU-neutral"}'
```

Ожидаемый ответ:

```http
HTTP/1.1 400 Bad Request
Content-Type: application/json

{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Invalid request",
    "details": {
      "issues": [
        {
          "code": "too_small",
          "minimum": 1,
          "type": "string",
          "message": "String must contain at least 1 character(s)",
          "path": ["text"]
        }
      ]
    },
    "requestId": "req_01J8Z3K4M5N6P7Q8R9S0T1U2V3"
  }
}
```

## 7. Как проверить контракт

```bash
cd control-plane
npx vitest run src/tests/http/schemas/radio.schemas.test.ts
```

Тесты проверяют нормализацию корректного TTS-запроса и отклонение пустого/слишком длинного текста. Полный сквозной вызов требует запущенных PostgreSQL, Redis и внешнего TTS-воркера.
