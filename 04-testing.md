# Проверка реализации и протокол тестирования

**Версия:** 1.0  
**Среда проверки:** Linux, Node.js 26.13.1, npm 12.2.3; Go, Flutter и Docker в среде отсутствуют.  
**Проверенная версия:** `control-plane` `f606a9b` + незакоммиченные TTS-тесты из этого изменения; `web-frontend` `ea98ed4`; `radio-engine` `f591428`; `frontend` `1793856`.

## 1. Что и как запускается

| Компонент | Команда | Что проверяет |
|---|---|---|
| control-plane | `cd control-plane && npm ci && npm test -- --run` | Vitest: 26 файлов, доменные и HTTP-тесты |
| control-plane | `cd control-plane && npm run build` | TypeScript-сборка |
| radio-engine | `cd radio-engine && go test ./... && go vet ./...` | Go-тесты и статический анализ |
| web-frontend | `cd web-frontend && npm ci && npm run lint && npm run typecheck` | ESLint и TypeScript |
| frontend | `cd frontend && flutter pub get && flutter test && flutter analyze` | Flutter widget-тест и анализатор |

В этой среде фактически выполнен только `control-plane`: `npm ci`, затем `npm test -- --run`. Результат после добавления TTS-тестов:

```text
Test Files  26 passed (26)
Tests       91 passed (91)
Duration    2.47s
```

Go, Flutter и Docker недоступны, поэтому соответствующие команды не запускались; это не означает, что проверки прошли.

## 2. Протокол ЛР5, вариант 1Б

**Свойство текущей версии:** валидация контракта `POST /stations/{id}/announcements/tts` не пропускает пустой и слишком длинный текст.
**Исходное требование/контракт:** FR-7, US-7, [interface-contract.md](interface-contract.md).
**Схема изменения:** [03-architecture.md](03-architecture.md).

| Поле | Значение |
|---|---|
| Начальное состояние | В `control-plane` есть `createTtsAnnouncementSchema`; UI TTS отключён |
| Действие | Вызвать схему с `text = "а".repeat(2001)`, `voiceId = "ru-RU-neutral"` |
| Ожидаемый результат | `safeParse.success === false`, issue с `path=["text"]`, `code="too_big"`, `maximum=2000` |
| Команда | `cd control-plane && npx vitest run src/tests/http/schemas/radio.schemas.test.ts` |
| Наблюдение | `4 passed`; тест «rejects empty TTS text and text longer than 2000 characters» прошёл |
| Вывод | Свойство валидации выполняется; CR-1 не меняет его, а подключает UI к этому контракту |

Дополнительно проверено, что корректный запрос нормализуется: `"  Добрый вечер!  "` → `"Добрый вечер!"`, `" ru-RU-neutral "` → `"ru-RU-neutral"`.

## 3. Таблица обязательных требований для ЛР6

Обязательными в разделе 2 [01-requirements.md](01-requirements.md) отмечены FR-1…FR-6 и FR-8. Для каждого требования приведена хотя бы одна воспроизводимая проверка. «Не выполнено» в фактическом результате означает, что проверка требует запущенного стека и недоступна в этой среде.

| Требование и сценарий | Исходные данные и действие | Ожидаемый результат | Фактический результат |
|---|---|---|---|
| FR-1 / US-1 | `npm test -- --run`; тесты `auth.service.test.ts`, `auth.controller.test.ts`, `token.service.test.ts` | Регистрация/вход выдают токены, неверные данные дают `401 INVALID_CREDENTIALS`, забаненный пользователь — `403 BANNED` | Выполнено: все 91 тест прошли, включая auth/token |
| FR-2 / US-2 | `createStationSchema.parse({name:"Main Radio"})`; затем `POST /stations` с cookie владельца | Схема подставляет `timezone=Europe/Moscow`, `isPublic=true`, `bitrate=192`; API создаёт станцию со slug и mount | Схема: выполнено (тест «applies station defaults…»). API с БД: не выполнено в этой среде |
| FR-3 / US-3 | `POST /playlists/:id/items/upload` с `midnight_city.mp3`, MIME `audio/mpeg` | `201`, `Track` с `bucket/objectKey/versionId/durationMs`, объект в MinIO | Не выполнено: требуется PostgreSQL, MinIO и запущенный backend. Косвенно: `keyBuilder.test.ts` прошёл |
| FR-4 / US-4 | Владелец станции с активным плейлистом нажимает «В эфир» | `desiredState=on_air`, engine получает станцию/очередь, `POST .../play`, поток доступен | Не выполнено: требуется Docker/radio-engine/Icecast. Автоматического теста `startStation` сейчас нет |
| FR-4 / US-4b | Владелец станции без активного плейлиста нажимает «В эфир» | `400 NO_ACTIVE_PLAYLIST` «Select playlist before start»; `desiredState` не меняется, вызовов engine нет | Статически подтверждено по `playback.service.ts:86-109`; динамически не выполнено |
| FR-5 / US-5 | `npm test -- --run`; `playlistOrder.service.test.ts` | Полный reorder без дублей; двухфазные позиции; shuffle не теряет элементы | Выполнено: тесты прошли |
| FR-6 / US-6 | `PUT /stations/:id/schedule/daily` с двумя слотами; перевести время слота | Сохраняются слоты, при наступлении времени меняется активный плейлист и пересобирается очередь | Не выполнено: требуется БД и работающий backend |
| FR-8 / US-8 | Открыть `/listen/:slug`, нажать «Слушать» | Публичные данные и runtime без токена; `<audio>` играет MP3-поток Icecast | Не выполнено: требуется запущенный frontend и Icecast. В production нужен внешний ingress |

## 4. Ограничения проверки

1. Нет Docker — нельзя поднять PostgreSQL, Redis, MinIO, Icecast и полный стек.
2. Нет Go и Flutter — нельзя выполнить `go test`, `go vet`, `flutter test`, `flutter analyze`.
3. `web-frontend` не имеет тестового раннера; доступны только lint/typecheck, которые в этой среде не запускались.
4. Ручные проверки FR-2, FR-3, FR-4, FR-6, FR-8 нужно повторить на машине с Docker и браузером; после этого обновить столбец «Фактический результат».
