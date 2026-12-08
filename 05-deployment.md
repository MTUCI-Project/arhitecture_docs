# Развёртывание и демонстрация

**Версия:** 1.0  
**Связано:** [04-testing.md](04-testing.md), [architecture/08-deployment.md](architecture/08-deployment.md), [README.md](../README.md)

## 1. Текущее состояние развёртывания

В корне подготовлен черновик [`docker-compose.yaml`](../docker-compose.yaml) с сервисами `app` (веб-панель) и `tests` (тесты `control-plane`), а также инфраструктурой, `api` и `radio-engine`. **Он не проверен запуском**, потому что в среде подготовки нет Docker. Дополнительно есть три отдельных файла:

| Файл | Что поднимает | Когда использовать |
|---|---|---|
| `control-plane/docker-compose.dev.yml` | PostgreSQL 15, Redis 7, MinIO, Adminer, RedisInsight | локальная разработка backend |
| `radio-engine/docker-compose.yml` | Icecast, MinIO, Redis, сам `radio-engine` | локальная проверка аудиоконвейера |
| `radio-engine/docker-compose.prod.yml` | Icecast, MinIO + init buckets, Redis, `radio-engine`, nginx | production-развёртывание движка |

**Ограничение:** структура единого Compose подготовлена, но требование ЛР6 «из чистой копии через один `docker-compose.yaml` запускаются и тесты, и приложение» ещё не подтверждено прогоном. Также нет Dockerfile для `control-plane` и `web-frontend`: сервисы `api`, `app` и `tests` используют образ `node:22-bookworm` с bind-mount исходников. В текущей среде Docker отсутствует, поэтому проверить контейнеризацию нельзя.

## 2. Требования к машине

- Docker Engine 24+ и Docker Compose v2 (для контейнерного запуска).
- Node.js 22+ и npm (для локального запуска backend и web).
- Go 1.25+ и FFmpeg (для локального запуска `radio-engine`).
- Свободные порты: `3000` (control-plane), `5173` (web dev), `5432` (PostgreSQL), `6379` (Redis), `9000/9001` (MinIO), `8000` (Icecast), `8080` (radio-engine).

## 3. Подготовка окружения

```bash
# control-plane
cd control-plane
cp .env.example .env          # заполнить DATABASE_URL, REDIS_*, MINIO_*, JWT_*, RADIO_ENGINE_*

# web-frontend
cd ../web-frontend
cp .env.example .env          # VITE_API_URL, VITE_WS_URL, VITE_APP_NAME

# radio-engine
cd ../radio-engine
cp .env.example .env          # MINIO_*, REDIS_*, ICECAST_*, FFMPEG_PATH
```

Секреты не коммитятся. Полная матрица переменных — в [architecture/08-deployment.md](architecture/08-deployment.md).

## 4. Локальный запуск

### 4.1 Инфраструктура и backend

```bash
cd control-plane
npm install
docker compose -f docker-compose.dev.yml up -d
npm run prisma:generate
npm run prisma:migrate
npm run prisma:seed
npm run dev
```

Backend: <http://localhost:3000>, Swagger: <http://localhost:3000/docs>.

### 4.2 Веб-панель

```bash
cd web-frontend
npm install
npm run dev
```

Панель: <http://localhost:5173>.

### 4.3 Аудиодвижок

```bash
cd radio-engine
docker compose up --build
```

Icecast: <http://localhost:8000>, API движка: <http://localhost:8080/v1/stations>, health: <http://localhost:8080/health/ready>.

### 4.4 Запуск через корневой Compose (черновик, не проверен)

```bash
# из корня рабочей директории
docker compose config --quiet          # проверка синтаксиса
docker compose run --build --rm -T tests   # однократный прогон тестов control-plane
docker compose up --build app         # веб-панель + api + radio-engine + инфраструктура
```

Панель: <http://localhost:4173>, API: <http://localhost:3000>, Icecast: <http://localhost:8000>. Остановка:

```bash
docker compose down
```

## 5. Демонстрационные данные

1. Запустить инфраструктуру и применить миграции/seed.
2. Войти пользователем из `SEED_USER_EMAIL` / `SEED_USER_PASSWORD` (или администратором `SEED_ADMIN_EMAIL` / `SEED_ADMIN_PASSWORD`).
3. Создать станцию, плейлист и загрузить 2–3 коротких трека.
4. Назначить плейлист активным и нажать «В эфир».
5. Для TTS: открыть объявления, ввести текст, отправить; дождаться `ready → sent`.
6. Для публичной проверки открыть `/listen/{slug}` в другом браузере без авторизации.

Для быстрой демонстрации FR-4b (ошибка) создать станцию без активного плейлиста и нажать «В эфир» — ожидается `400 NO_ACTIVE_PLAYLIST`.

## 6. Остановка

```bash
# если использовался корневой Compose
docker compose down

# если использовались отдельные Compose-файлы
cd control-plane && docker compose -f docker-compose.dev.yml down
cd ../radio-engine && docker compose down
```

Если используется production-compose движка:

```bash
cd radio-engine
docker compose -f docker-compose.prod.yml down
```

Тома MinIO/Redis/PostgreSQL удаляются только при явном `down -v`; по умолчанию данные сохраняются.

## 7. Проверка перед защитой

```bash
# тесты backend
cd control-plane && npm test -- --run

# сборка backend
npm run build

# web
cd ../web-frontend && npm run lint && npm run typecheck && npm run build

# engine
cd ../radio-engine && go test ./... && go vet ./...

# flutter
cd ../frontend && flutter test && flutter analyze
```

Признак готовности: все команды завершаются с кодом 0, а сценарии FR-1…FR-6 и FR-8 из [04-testing.md](04-testing.md) воспроизводятся на запущенном стеке.
