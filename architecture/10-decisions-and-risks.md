# Архитектурные решения, риски и рекомендации

> В репозиториях нет формальных ADR-файлов. Ниже — решения, **реконструированные из кода и документации**, с последствиями, которые важно понимать при доработке системы.

## 1. Реализованные архитектурные решения

### ADR-1 — разделение control-plane и radio-engine

**Решение:** durable-состояние (пользователи, станции, плейлисты, расписания) хранится в `control-plane`; `radio-engine` — stateless worker с runtime-окном до 5 треков.

**Обоснование:** аудиоконвейер требует вычислительных ресурсов реального времени и интенсивного FFmpeg/Icecast; его можно масштабировать и пересоздавать независимо от бизнес-логики.

**Последствия:**

- после рестарта движка backend обязан сделать `reconcileOnAirStations()`;
- несколько worker'ов возможны, но выбор станции — ответственность backend;
- любая новая команда эфира должна быть реализована в обоих контрактах (backend client + engine API).

Источники: `radio-engine/README.md:3,32,183`, `control-plane/src/domain/radio/runtime.service.ts:262-283`.

### ADR-2 — Redis Streams как шина событий

**Решение:** движок публикует `XADD radio.events` с envelope (`eventId`, `sequence`, ...), backend читает через `XREAD` (фоновый consumer) и `XREVRANGE` (runtime).

**Последствия:**

- at-least-once доставка → дедупликация по `eventId` в `EngineEvent`;
- `sequence` позволяет обнаружить разрывы, но сейчас это не делается;
- stream без `MAXLEN` растёт неограниченно;
- consumer groups не используются, `lastId` сбрасывается на `0-0`.

### ADR-3 — tsoa как единственный источник HTTP-роутинга

**Решение:** API описывается декораторами в контроллерах, `tsoa spec && tsoa routes` генерирует `src/generated/swagger.json` и `routes.ts`.

**Последствия:** все изменения API требуют перегенерации; OpenAPI автоматически доступен фронтенду, но копия `swagger.json` в `web-frontend` синхронизируется вручную.

### ADR-4 — кодогенерация API-клиента через Orval

**Решение:** `web-frontend` генерирует типы и функции из `openapi/swagger.json`, но использует не сгенерированные хуки, а ручные обёртки TanStack Query.

**Последствия:** актуальные типы DTO, но дублирование query keys и ручная инвалидация; сгенерированные хуки — мёртвый вес (~93 файла).

### ADR-5 — кодек MP3 и mixer на Go + FFmpeg

**Решение:** FFmpeg декодирует в 48 kHz stereo f32le и кодирует MP3 долгоживущим процессом; Go микширует PCM (crossfade, ducking, limiter) блоками 20 мс.

**Последствия:** predictor-задержки минимальны; один энкодер на активное source-соединение; декод каждого трека заново; PCM временно лежит в `os.TempDir()` вне лимита кеша.

### ADR-6 — аутентификация cookie + JWT с Redis-blacklist

**Решение:** httpOnly cookies для браузера, `tokens=body`/`X-Client-Type` для небраузерных, отзыв по `jti` в Redis.

**Последствия:** Bearer-fallback только не в prod; web-frontend всё равно дублирует токены в localStorage (для WS `?token=`), расширяя XSS-поверхность.

### ADR-7 — ручная реализация WebSocket без библиотеки `ws`

**Решение:** `http/ws/radio.ws.ts` сам делает handshake RFC6455 и кодирует кадры; канал только для чтения runtime.

**Последствия:** нет зависимостей, но нет inbound-команд, ping-кадров и эффективной подписки — сервер каждые 1 с делает `loadRuntime()` (Redis + БД) **на каждого клиента**.

### ADR-8 — Flutter-клиент как автономный прототип

**Решение (фактическое):** в HEAD приложение работает с локальным SQLite и `DeviceFileSource`; серверный слой удалён.

**Последствия:** мобильное приложение не участвует в эфире и не использует API control-plane; его интеграция — отдельный проект (см. `05-mobile-frontend.md`, раздел 9).

## 2. Реестр рисков

| # | Риск | Вероятность | Влияние | Митигация |
|---|---|---|---|---|
| R1 | Расхождение контрактов из-за ручной синхронизации OpenAPI/engine-contract | Высокая | Высокое | автогенерация и проверка контрактов в CI; единый источник DTO для queue |
| R2 | Потеря событий при `ErrQueueFull` (8192) и разрывы `sequence` | Средняя | Среднее | обрабатывать ошибку `Publish`, метрика потерь, мониторинг `event_backlog` непрерывно |
| R3 | Неограниченный рост Redis Stream `radio.events` | Высокая | Высокое | `XADD ... MAXLEN ~` + trim, TTL и consumer groups, ретеншн-политика |
| R4 | Prod-топология не экспонирует Icecast | Высокая | Критическое | добавить ingress/маршрут на `:8000` и healthcheck потока |
| R5 | Дубли `announcement.failed` и бесконечный рост `seenCommands` | Средняя | Низкое/среднее | единая точка emit ошибки, TTL/LRU для seenCommands |
| R6 | Зависание `DeleteStation` из-за отсутствия write deadline у Icecast | Средняя | Среднее | таймаут на `<-r.done`, `SetWriteDeadline` на conn |
| R7 | Уже выданные JWT продолжают работать после бана | Средняя | Высокое | проверять `isBanned` в `expressAuthentication`, вызывать guard |
| R8 | XSS-риск из-за JWT в localStorage и в query WS | Средняя | Высокое | только httpOnly cookie, WS-аутентификация через cookie/одноразовый билет |
| R9 | CORS hardcode + `trust proxy` отключён | Высокая | Среднее | конфигурируемый origin и `trust proxy` в проде |
| R10 | Нет production Dockerfile/migrations для control-plane | Высокая | Высокое | добавить образ и `prisma migrate deploy` в deployment pipeline |
| R11 | Конфликт портов/инстансов Redis и MinIO в двух dev-стеках | Высокая | Среднее | единый root-compose или разные порты/env |
| R12 | Отсутствие тестов в web-frontend и Flutter | Высокая | Среднее | smoke/unit/e2e тесты, CI с `typecheck`/`lint`/`analyze` |
| R13 | Медиа-валидация только по MIME, без magic bytes | Средняя | Среднее | подключить `file-type`, проверять контейнер/кодек |
| R14 | Секреты в `.env` движка, закоммиченном в git | Факт | Высокое | ротация секретов, удаление файла из индекса, secret manager |
| R15 | WS-рассылка делает запросы к Redis/БД на каждого клиента каждую секунду | Высокая | Среднее | общий кэш runtime на сервер, fan-out по подпискам |
| R16 | `maxRetriesPerRequest: null` и чтение с `0-0` → полный рескан stream на старте | Средняя | Среднее | consumer groups + сохранение lastId |

## 3. Рекомендуемый план доработки

### Приоритет P0 — блокирует корректный прод

1. **Доступ слушателей к эфиру:** пробросить Icecast или добавить маршрут `/stations/*` в nginx; проверить stream end-to-end.
2. **Секреты и сеть:** удалить `.env` из git, ротировать секреты, настраиваемый CORS, `trust proxy`, production JWT/engine-token.
3. **Production-deploy control-plane:** Dockerfile, `prisma migrate deploy`, healthcheck, Swagger только для dev.
4. **Контракты:** добавьте в CI проверку, что `engine.client.ts` формирует payload, совместимый с `DisallowUnknownFields` движка (уже есть юнит-тест — запускать его в CI).

### Приоритет P1 — надёжность эфира

5. Обработка `ErrQueueFull`, метрика потерь событий, непрерывное обновление `event_backlog`.
6. `MAXLEN` на `radio.events` и/или consumer groups с сохранением `lastId`.
7. Таймауты на `DeleteStation` и запись в Icecast; исправить дубли `announcement.failed` и очистку `seenCommands`.
8. Единый WS-runtime кэш / подписки вместо опроса на клиента.
9. Проверка `isBanned` при каждом запросе с токеном.

### Приоритет P2 — качество и интеграция клиентов

10. Синхронизация OpenAPI: генерировать копию для `web-frontend` из `src/generated/swagger.json` автоматически.
11. Переход web-frontend на httpOnly-cookie only (или безопасный WS-ticket), убрать localStorage-токены; починить роут `/dashboard` и меню `/admin`.
12. Тесты и CI для web-frontend (`vitest`/`playwright`, `typecheck`, `lint`).
13. Интеграция Flutter с backend по открытому API; удалить `main copy 2.dart` и пустые файлы, починить analyzer и тесты.
14. Внедрить `file-type` для проверки загружаемого аудио.

## 4. Что уже работает хорошо

- Чёткое разделение «состояние vs исполнение» и:idempotent-ключи (`eventId`, `commandId`, `revision`).
- Полная генерация роутов и OpenAPI из контроллеров tsoa.
- Богатая модель RBAC (28 прав) и отзыв JWT через Redis.
- Ограниченная конкуренция в движке (актор на станцию, bounded prefetch, single-flight загрузок).
- Локальный disk cache с LRU-вытеснением и retry backoff для внешних систем.
- Структура web-frontend по FSD и типизированный слой API.
- 26 тестов backend и набор юнит-тестов аудиоконвейера.
