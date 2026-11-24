# Моделирование системы Oncast

**Версия:** 1.0  
**Источник:** раздел 4 [01-requirements.md](01-requirements.md) (задача 3).

## 4. Модели системы

Модели восстановлены по существующему коду и поведению. Исходники (Mermaid `.mmd`) и экспорт в PNG находятся в каталоге [`docs/diagrams/`](diagrams/).

| № | Диаграмма | Назначение | Файл | Что иллюстрирует |
|---|---|---|---|---|
| D1 | Контекст | Показать границу Oncast, пользователей и внешние системы | [context.mmd](diagrams/context.mmd) · [PNG](diagrams/context.png) | FR-1…FR-10, NFR-4 |
| D2 | Деятельность | Основной бизнес-процесс «от трека до эфира» | [activity.mmd](diagrams/activity.mmd) · [PNG](diagrams/activity.png) | FR-2, FR-3, FR-4, FR-8 |
| D3 | Варианты использования | Согласовать варианты с требованиями | [use-case.mmd](diagrams/use-case.mmd) · [PNG](diagrams/use-case.png) | FR-1…FR-10 |
| D4 | Последовательность (успех) | Запуск эфира и появление потока | [sequence-start-stream.mmd](diagrams/sequence-start-stream.mmd) · [PNG](diagrams/sequence-start-stream.png) | FR-4, US-4 |
| D5 | Последовательность (ошибка) | Запуск без активного плейлиста | [sequence-start-error.mmd](diagrams/sequence-start-error.mmd) · [PNG](diagrams/sequence-start-error.png) | FR-4, US-4b |
| D6 | Классы / данные | Структура пяти сущностей предметной области | [class-domain.mmd](diagrams/class-domain.mmd) · [PNG](diagrams/class-domain.png) | раздел 1, FR-2…FR-7 |
| D7 | Состояния | Жизненный цикл объекта `Announcement` | [state-announcement.mmd](diagrams/state-announcement.mmd) · [PNG](diagrams/state-announcement.png) | FR-7, US-7 |

**Обоснование выбора объекта для диаграммы состояний:** в системе есть несколько объектов с жизненным циклом (`Station.desiredState`, `Announcement.status`). Для модели выбран `Announcement`, так как его переходы `queued → generating → ready → sent` и `failed` явно прослеживаются в коде (`AnnouncementJob`) и в контракте TTS (`tts.requests` / `tts.events`).

**Замечание о формате:** диаграммы D1–D7 восстановлены по коду; подписи вариантов использования содержат ссылки на FR-n, а последовательности — на US-n. Экспорт в PNG выполнен из тех же определений, что и Mermaid-исходники.
