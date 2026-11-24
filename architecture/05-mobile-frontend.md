# `frontend` — Flutter-приложение (текущее состояние)

> ⚠️ **Автономный прототип.** В HEAD ветки `main` (`1793856 release`) приложение не обращается к `control-plane`: покупка/авторизация имитируются, треки хранятся локально в SQLite и воспроизводятся с устройства. HTTP/WebSocket-клиент был удалён коммитом `d34b4ca` и доступен только в git-истории.

## 1. Назначение и стек

- Package `oncast`, версия `1.0.0+1`, `publish_to: none`: `pubspec.yaml:1-5,19`.
- README — стандартный шаблон Flutter, без описания бизнес-логики.
- Dart SDK `^3.10.4`; Flutter stable revision `f6ff1529fd6d8af5f706051d9251ac9231c83407` (`.metadata:6-10`); analyzer — `flutter_lints/flutter.yaml` без кастомных правил.

| Зависимость | Версия | Использование |
|---|---|---|
| `flutter_svg` | 2.3.0 | инлайн-SVG иконки через `SvgPicture.string` |
| `path` | 1.9.1 | путь к БД, разбор имени файла |
| `sqflite` | 2.4.2+1 | локальная БД `oncast.db` |
| `path_provider` | 2.1.6 | `getDatabasesPath()` |
| `connectivity_plus` | 7.2.0 | статус сети |
| `file_picker` | 11.0.2 | импорт mp3/m4a/wav |
| `audioplayers` | 6.7.1 | воспроизведение локальных файлов |

`http` есть только как транзитивная зависимость; прямого HTTP-клиента, `web_socket_channel`, `flutter_dotenv`, `flutter_secure_storage` в текущем `pubspec.yaml` нет.

## 2. Два сосуществующих варианта

```mermaid
flowchart TB
    subgraph CUR["Актуальная сборка — lib/main.dart"]
      M["main()"] --> AO["OncastApp\nConnectivityService overlay"]
      AO --> AS[AuthScreen / RegisterScreen\nимитация, без backend]
      AS --> MS[MainScreen\n4 таба + mini-player]
      MS --> DB[(SQLite oncast.db)]
      MS --> AP[PlayerController\nDeviceFileSource]
    end
    subgraph ARC["Архив — lib/main copy 2.dart (не собирается)"]
      OM["main()"] --> APP["App 'Relia'\nFutureBuilder → /auth / /welcome / /mainScreen"]
      APP --> API[ApiService + FlutterSecureStorage\n+ WebSocketChannel]
      API --> OLD[/auth/*, /users/me, /onboarding/*,\n/chat/*, /assistant/*, /events, /todos/]
    end
    ARC -.->|"удалено в d34b4ca"| CUR
```

Исторический слой (`ApiService`, `appConfig`, `AuthMain`, `mainChat`, `mainInfo`) удалён в `d34b4ca`; `main copy 2.dart` создан там же как копия прежнего entrypoint и содержит ссылки на отсутствующие файлы/пакеты — `flutter analyze` выдаст ошибки, но сборка активного приложения от него не зависит.

## 3. Entrypoint, навигация и состояние

`lib/main.dart:9-69`:

1. `WidgetsFlutterBinding.ensureInitialized()` → `runApp(const OncastApp())` (асинхронной инициализации нет).
2. `OncastApp` подписывается на `ConnectivityService` (ChangeNotifier) и при изменении сети делает `setState`.
3. `MaterialApp`: `title: 'oncast'`, `initialRoute: '/'`, Material 3, seed `Color(0xFF66DEDD)`, через `builder` поверх всех маршрутов показывается `NoInternetScreen`, если нет сети.
4. Маршруты: `/` → `AuthScreen`, `/register` → `RegisterScreen`, `/register-code` → `RegisterCodeScreen`, `/home` → `MainScreen`.

`MainScreen` (`lib/Main/mainScreen.dart:44-144`): `IndexedStack` + `BottomNavigationBar` с табами «Плейлисты», «Музыка», «Календарь», «Профиль»; поверх — `Positioned` mini-player; в `initState()` fire-and-forget `PlayerController.instance.initialize()`.

Состояние: `setState` в StatefulWidget, `ChangeNotifier` (`ConnectivityService`, `PlayerController`), `FutureBuilder` для списков, синглтоны `AppDatabase.instance`, `PlayerController.instance`, `InternetService()`. BLoC/Provider/Riverpod/GetX отсутствуют.

```mermaid
stateDiagram-v2
    [*] --> Auth: initialRoute '/'
    Auth --> Home: «Войти» / Google → pushReplacementNamed('/home')
    Auth --> Register: «Зарегистрироваться» → pushNamed('/register')
    Register --> RegisterCode: валидация Form → pushReplacementNamed
    RegisterCode --> Home: любые 4 цифры → pushReplacementNamed
    Home --> Profile: таб «Профиль»
    Profile --> Auth: «Выйти» → pushReplacementNamed('/')
    Home --> PlaylistDetails: MaterialPageRoute
```

## 4. Локальная база данных

`lib/Database/app_database.dart` — синглтон, файл `oncast.db`, `version: 4`.

```mermaid
erDiagram
    playlists ||--o{ tracks : contains
    playlists ||--o| calendar_assignments : "REFERENCE (не используется в UI)"
    radio_stations ||--o{ radio_slots : contains
    playlists ||--o| radio_slots : "REFERENCE"

    playlists {
        text id PK
        text title
        text subtitle
        text accent
        text createdAt
    }
    tracks {
        text id PK
        text playlistId FK
        text title
        text artist
        text cover
        text filePath
    }
    player_state {
        integer id PK "CHECK(id=1)"
        text sourceType "library | playlist"
        text sourceId
        text currentTrackId
        integer currentIndex
        integer isPlaying
        text updatedAt
    }
    calendar_assignments {
        text id PK
        text date UK
        text playlistId
        text note
    }
    radio_stations {
        text id PK
        text title
        text accent
        text createdAt
    }
    radio_slots {
        text id PK
        text dayDate
        text slotTime
        text stationId FK
        text playlistId
        text note
    }
```

Миграции: v2 — `tracks.filePath` + `player_state`; v3 — `radio_slots`; v4 — `radio_stations`, `radio_slots.stationId` (старым записям проставляется `1`). Seed: 1 станция «Моя первая станция», 4 плейлиста («Ночной вайб», «Тренировка», «Кофе и работа», «Отдых»), 3 трека без `filePath`. `calendar_assignments` в текущем UI не используется — календарь работает с `radio_slots`.

## 5. Плеер и календарь

`PlayerController` (`lib/Main/player_controller.dart`) — синглтон `ChangeNotifier`:

- `initialize()` создаёт `AudioPlayer`, слушает `onDurationChanged`, `onPositionChanged`, `onPlayerComplete → playNext()`, вызывает `restoreState()`;
- `playQueue({queue, startIndex, sourceType, sourceId})` копирует очередь, сохраняет состояние в SQLite и запускает `_playCurrent()`;
- `togglePlayback/playNext/playPrevious` — циклические переходы по очереди (`% queue.length`);
- `_playCurrent()` использует **только** `DeviceFileSource(filePath)` отсутствие пути = плеер «бумажный» (без ошибки для пользователя);
- `restoreState()` восстанавливает очередь из плейлиста или всех треков и, если сохранено `isPlaying=1`, **сразу начинает воспроизведение**;
- mini-player (`mainScreen.dart:146-317`): `_MarqueeText`, `Slider` (`#FFD54F`), prev/play/next, подписка на `addListener`.

Импорт (`mainMusic.dart:30-65`): `FilePicker` с расширениями mp3/m4a/wav, разбор `Artist - Title`, добавление в первый плейлист или создание «Импорт», `cover='#1B3A6A'` (hex-цвет, не изображение).

Календарь (`mainCalendar.dart`): горизонтальный список станций, полоса из 9 дней, сетка месяца (42 дня), слоты с редактированием, `showTimePicker`, bottom sheet выбора плейлиста. Даты — строки `YYYY-MM-DD`, подписи по-русски. **Автоматического запуска эфира по расписанию нет** — это только планирование в SQLite.

## 6. Сеть, авторизация, realtime

```mermaid
flowchart LR
    A[AuthScreen: Email/Пароль\nGoogle] -->|pushReplacementNamed| H[MainScreen]
    R[RegisterScreen: Form + regex] -->|pushReplacementNamed| C[RegisterCodeScreen\nлюбые 4 цифры]
    C --> H
    H -.->|"нет вызовов API"| API[(control-plane)]
    NET[ConnectivityService] -->|onConnectivityChanged| OVL[NoInternetScreen overlay]
```

- «Войти через Google» и «Войти» — просто навигация на `/home`: нет `TextEditingController`, нет валидации, нет запроса к серверу (`auth_screen.dart:63-66,148-151`).
- Регистрация проверяет regex email (`^[\w-\.]+@([\w-]+\.)+[\w-]{2,4}$`) и пароля (`^(?=.*[A-Za-z])(?=.*\d).{8,}$`), но данные никуда не отправляются: `registerScreen.dart:113-116`.
- Подтверждение: любые 4 цифры → `/home` + SnackBar «Почта подтверждена».
- Профиль захардкожен: `Nikita` / `nikita@example.com` (`mainSettings.dart:65-67`).
- Проверка сети — наличие интерфейса через `Connectivity`, а не запрос к бэкенду. `InternetService()` дублирует `ConnectivityService` и используется только архивным entrypoint.
- WebSocket в текущей сборке отсутствует. Исторический чат (`/ws/chat?access_token=...`) удалён.

## 7. Платформы

| Платформа | Конфигурация | Ограничения |
|---|---|---|
| Android | `com.example.oncast`, compile/target SDK из Flutter, Java/Kotlin 17, Gradle 8.14, AGP 8.11.1; `MainActivity` — пустой `FlutterActivity` | release подписан debug-ключом; явных разрешений INTERNET/NETWORK_STATE нет |
| iOS | deployment target 13.0, `com.example.oncast`, стандартный `AppDelegate` | нет описаний разрешений (запись аудио не используется) |
| Web | шаблон `index.html`, `manifest.json` standalone/portrait | цвета `#0175C2` шаблона; sqflite/file_picker/audioplayers не полностью поддерживаются → функционально ограничен |
| macOS | `com.example.oncast`, sandbox, зарегистрированы audioplayers/connectivity/file_picker/sqflite | debug: `network.server`, `allow-jit` |
| Windows | CMake `oncast`, C++17 | в generated registrar **нет sqflite/path_provider/file_picker** |
| Linux | `com.example.oncast`, GTK3, C++14 | зарегистрирован только audioplayers; нет sqflite/path_provider/file_picker |

`flutter_launcher_icons.yaml` и `pubspec.yaml` дублируют конфигурацию иконок с разными исходниками (`applogo.png` vs `applogo.svg`). Из 27 ассетов в `flutter.assets` объявлены только 5 SVG; большая часть иконок вшита строками в Dart-коде. Шрифты и локализация не подключены: строки захардкожены по-русски, часть дефолтов — по-английски.

## 8. Тесты и качество

- `test/widget_test.dart` — неизменённый шаблон счётчика: импортирует `package:oncast/main.dart`, но вызывает несуществующий `const MyApp()`; настоящих тестов нет.
- Мёртвый код, ломающий `flutter analyze`: `lib/Register/registerMain.dart` ссылается на пустой `ApiService`; `main copy 2.dart` импортирует `flutter_dotenv`, пустые/отсутствующие файлы и несуществующие экраны онбординга.
- `lib/Api/appConfig.dart`, `lib/Api/apiService.dart`, `lib/Auth/authMain.dart`, `lib/welcome/nextMain.dart` — пустые файлы (0 B).
- `PlayerController.initialize()` не ожидается в `MainScreen.initState()` — состояние может восстановиться после первого кадра; при `isPlaying=1` в БД воспроизведение начнётся автоматически.
- `LoaderScreen` и `calendar_assignments` не используются; `WillPopScope` устарел.

## 9. Что нужно для интеграции с системой

Практический путь от прототипа к полноценному мобильному клиенту (оценка, не текущий код):

1. Восстановить сетевой слой по открытому контракту control-plane (`/auth/login|refresh`, `/users/me`, `/stations`, `/public/stations/:slug/runtime`) — использовать `tokens=body` или `X-Client-Type: mobile|bearer`, хранить токены в `flutter_secure_storage`.
2. Заменить локальные `radio_stations/radio_slots` на проекцию runtime из API/WS; оставить SQLite как офлайн-кэш.
3. Заменить `DeviceFileSource` на stream URL станции (`PUBLIC_STREAM_BASE_URL/stations/:id.mp3`) в `audioplayers`; прогресс брать из `currentTrack`, а не из позиции плеера.
4. Удалить `main copy 2.dart` и пустые файлы, переименовать папки под Dart style (`lib/api`, `lib/auth`, `lib/...`), починить тесты и analyzer.
5. Обновить platform-конфиги (applicationId, release-signing, разрешения INTERNET, web/desktop-плагины).
