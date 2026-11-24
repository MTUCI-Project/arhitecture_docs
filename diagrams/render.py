#!/usr/bin/env python3
"""Render PNG exports for the Mermaid sources in this directory.

Mermaid CLI is not available in the environment, so the PNG files are drawn
from the same diagram definitions with Pillow. The .mmd files remain the
editable sources of truth.
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONT = "/usr/share/fonts/liberation/LiberationSans-Regular.ttf"
FONT_BOLD = "/usr/share/fonts/liberation/LiberationSans-Bold.ttf"
MONO = "/usr/share/fonts/liberation/LiberationMono-Regular.ttf"

F18 = ImageFont.truetype(FONT, 18)
F16 = ImageFont.truetype(FONT, 16)
F14 = ImageFont.truetype(FONT, 14)
F20B = ImageFont.truetype(FONT_BOLD, 20)
F16B = ImageFont.truetype(FONT_BOLD, 16)
F13M = ImageFont.truetype(MONO, 13)

BLUE = "#3367d6"
DARK = "#102a53"
GREEN = "#2e7d32"
ORANGE = "#b45309"
GREY = "#555555"
PALE = "#eef4ff"
PALE_GREEN = "#e8f5e9"
PALE_ORANGE = "#fff3e0"


def canvas(w, h, title):
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    d.text((30, 18), title, font=F20B, fill=DARK)
    return img, d


def wrap(text, max_width, font):
    lines = []
    for raw in str(text).split("\n"):
        words = raw.split()
        if not words:
            lines.append("")
            continue
        cur = ""
        for word in words:
            trial = f"{cur} {word}".strip()
            if cur and d_text_width(trial, font) > max_width:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
    return lines


def d_text_width(text, font):
    box = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), text, font=font)
    return box[2] - box[0]


def node(d, x, y, w, h, text, fill=PALE, outline=BLUE, shape="rect", font=F16, radius=12):
    if shape == "ellipse":
        d.ellipse((x, y, x + w, y + h), fill=fill, outline=outline, width=2)
    elif shape == "round":
        d.rounded_rectangle((x, y, x + w, y + h), radius=radius, fill=fill, outline=outline, width=2)
    elif shape == "cylinder":
        d.rectangle((x, y + 12, x + w, y + h - 12), fill=fill, outline=outline, width=2)
        d.ellipse((x, y, x + w, y + 24), fill=fill, outline=outline, width=2)
        d.ellipse((x, y + h - 24, x + w, y + h), fill=fill, outline=outline, width=2)
    else:
        d.rectangle((x, y, x + w, y + h), fill=fill, outline=outline, width=2)

    lines = wrap(text, w - 20, font)
    lh = font.size + 4
    ty = y + max(6, (h - len(lines) * lh) // 2)
    for line in lines:
        tw = d_text_width(line, font)
        d.text((x + (w - tw) // 2, ty), line, font=font, fill=DARK)
        ty += lh


def arrow(d, x1, y1, x2, y2, label=None, color=GREY, font=F14, label_dx=0, label_dy=-4):
    d.line((x1, y1, x2, y2), fill=color, width=2)
    import math
    ang = math.atan2(y2 - y1, x2 - x1)
    size = 10
    p1 = (x2, y2)
    p2 = (x2 - size * math.cos(ang - 0.45), y2 - size * math.sin(ang - 0.45))
    p3 = (x2 - size * math.cos(ang + 0.45), y2 - size * math.sin(ang + 0.45))
    d.polygon([p1, p2, p3], fill=color)
    if label:
        mx, my = (x1 + x2) // 2 + label_dx, (y1 + y2) // 2 + label_dy
        tw = d_text_width(label, font)
        d.rectangle((mx - tw // 2 - 3, my - 8, mx + tw // 2 + 3, my + 10), fill="white")
        d.text((mx - tw // 2, my - 7), label, font=font, fill=color)


def boundary(d, x, y, w, h, label):
    d.rectangle((x, y, x + w, y + h), outline="#9aa7b8", width=2)
    d.text((x + 12, y + 8), label, font=F16B, fill="#6b7280")


def save(img, name):
    img.save(HERE / name)
    print(name)


# ---------------- D1: context ----------------
def render_context():
    img, d = canvas(1700, 940, "D1. Контекст системы Oncast")
    node(d, 60, 70, 220, 64, "Владелец станции", PALE_GREEN, GREEN, "round")
    node(d, 740, 70, 220, 64, "Слушатель", PALE_GREEN, GREEN, "round")
    node(d, 1420, 70, 220, 64, "Администратор", PALE_GREEN, GREEN, "round")
    boundary(d, 260, 190, 1180, 330, "Граница системы Oncast")
    node(d, 320, 280, 280, 80, "web-frontend\nReact SPA")
    node(d, 710, 280, 280, 80, "control-plane\nREST + WebSocket + RBAC")
    node(d, 1100, 280, 280, 80, "radio-engine\nаудиоконвейер")
    node(d, 60, 620, 250, 76, "PostgreSQL", "#f3f4f6", GREY, "cylinder")
    node(d, 360, 620, 300, 76, "Redis 7\nradio.events · tts.*", "#f3f4f6", GREY, "cylinder")
    node(d, 710, 620, 250, 76, "MinIO / S3", "#f3f4f6", GREY, "cylinder")
    node(d, 1010, 620, 250, 76, "Icecast\nMP3 mount", "#f3f4f6", GREY, "cylinder")
    node(d, 1310, 620, 260, 76, "Prometheus", "#f3f4f6", GREY, "cylinder")
    node(d, 1420, 280, 220, 64, "Внешний TTS", PALE_ORANGE, ORANGE, "round")
    arrow(d, 170, 134, 400, 280, "FR-1…FR-10")
    arrow(d, 1530, 134, 530, 280)
    arrow(d, 850, 134, 740, 280)
    arrow(d, 600, 320, 710, 320, "REST + WS")
    arrow(d, 850, 360, 710, 620, "PG")
    arrow(d, 900, 360, 500, 620, "Redis")
    arrow(d, 990, 360, 790, 620, "S3")
    arrow(d, 990, 320, 1100, 320, "/v1")
    arrow(d, 1240, 360, 400, 620, "GetObject")
    arrow(d, 1240, 320, 1010, 620, "source PUT")
    arrow(d, 1135, 696, 850, 134, "поток")
    arrow(d, 1330, 344, 500, 696, "tts.events")
    arrow(d, 1240, 360, 1390, 620, "/metrics")
    save(img, "context.png")


# ---------------- D2: activity ----------------
def render_activity():
    img, d = canvas(1500, 1320, "D2. Деятельность: от трека до эфира")
    cx = 750
    node(d, cx - 150, 60, 300, 54, "Владелец вошёл в панель", PALE_GREEN, GREEN, "round")
    node(d, cx - 150, 155, 300, 60, "Создать станцию (FR-2)")
    node(d, cx - 150, 255, 300, 60, "Создать/выбрать плейлист")
    node(d, cx - 150, 355, 300, 60, "Загрузить аудио (FR-3)")
    d.polygon([(cx, 445), (cx + 130, 510), (cx, 575), (cx - 130, 510)], fill=PALE_ORANGE, outline=ORANGE)
    d.text((cx - 95, 498), "Активный плейлист?", font=F16, fill=DARK)
    node(d, 1080, 470, 340, 76, "400 NO_ACTIVE_PLAYLIST\n«Select playlist before start»", PALE_ORANGE, ORANGE, "round")
    node(d, 100, 470, 280, 60, "Выбрать активный плейлист")
    node(d, cx - 150, 615, 300, 60, "Нажать «В эфир» (FR-4)", PALE, BLUE, "round")
    node(d, cx - 200, 715, 400, 76, "radio-engine: кеш → decode → PCM\n→ mixer → MP3")
    node(d, cx - 190, 830, 380, 60, "Icecast: PUT /stations/{id}.mp3")
    node(d, cx - 190, 930, 380, 60, "XADD track.started / queue.low")
    node(d, cx - 210, 1030, 420, 60, "Слушатель открывает /listen/{slug} (FR-8)")
    node(d, cx - 150, 1130, 300, 54, "Слушатель слышит эфир", PALE_GREEN, GREEN, "round")
    for y1, y2 in [(114, 155), (215, 255), (315, 355), (415, 445)]:
        arrow(d, cx, y1, cx, y2)
    arrow(d, cx + 130, 510, 1080, 508, "нет")
    arrow(d, 380, 500, cx - 130, 510, "да")
    arrow(d, 1080, 546, 380, 530, "выбрать")
    arrow(d, 240, 500, cx - 150, 615)
    arrow(d, cx, 575, cx - 150, 615)
    arrow(d, cx, 675, cx, 715)
    arrow(d, cx, 791, cx, 830)
    arrow(d, cx, 890, cx, 930)
    arrow(d, cx, 990, cx, 1030)
    arrow(d, cx, 1090, cx, 1130)
    save(img, "activity.png")


# ---------------- D3: use cases ----------------
def render_usecase():
    img, d = canvas(1700, 1050, "D3. Варианты использования (FR-1…FR-10)")
    node(d, 40, 360, 200, 70, "Владелец станции", PALE_GREEN, GREEN, "round")
    node(d, 1450, 250, 200, 70, "Слушатель", PALE_GREEN, GREEN, "round")
    node(d, 1450, 700, 200, 70, "Администратор", PALE_GREEN, GREEN, "round")
    boundary(d, 300, 90, 1100, 920, "Oncast")
    cases = [
        (340, 150, "FR-1 Войти в систему"),
        (340, 260, "FR-2 Создать станцию"),
        (340, 370, "FR-3 Загрузить трек"),
        (340, 480, "FR-4 Управлять эфиром"),
        (340, 590, "FR-5 Управлять очередью"),
        (900, 150, "FR-6 Настроить расписание"),
        (900, 260, "FR-7 Добавить объявление"),
        (900, 370, "FR-8 Слушать эфир"),
        (900, 480, "FR-9 Администрировать"),
        (900, 590, "FR-10 Смотреть runtime"),
    ]
    for x, y, text in cases:
        node(d, x, y, 500, 72, text, PALE, BLUE, "ellipse", F16)
    for y in [186, 296, 406, 516, 626]:
        arrow(d, 240, 395, 340, y)
    arrow(d, 240, 395, 900, 626)
    arrow(d, 1450, 285, 1400, 406)
    arrow(d, 1450, 735, 1400, 516)
    arrow(d, 590, 296, 590, 370, "", "#9aa7b8")
    arrow(d, 590, 406, 590, 480, "", "#9aa7b8")
    arrow(d, 590, 516, 900, 626, "", "#9aa7b8")
    save(img, "use-case.png")


# ---------------- D4/D5: sequences ----------------
def draw_sequence(path, title, cols, messages, notes=(), width=2100, height=1300):
    img, d = canvas(width, height, title)
    positions = {label: x for x, label in cols}
    for x, label in cols:
        node(d, x - 75, 55, 150, 54, label, PALE, BLUE, "round", F14)
        d.line((x, 109, x, height - 60), fill="#c7ced9", width=1)
    y = 150
    for src, dst, text, label_dy in messages:
        x1 = positions[src]
        x2 = positions[dst]
        if src == dst:
            x2 = x1 + 120
        arrow(d, x1, y, x2, y, text, BLUE, F14, label_dy=label_dy)
        y += 78
    for x, y0, w, h, text in notes:
        node(d, x, y0, w, h, text, PALE_ORANGE, ORANGE, "rect", F14)
    save(img, path)


def render_sequences():
    cols4 = [(120, "Владелец"), (320, "web-frontend"), (560, "control-plane"),
             (820, "PostgreSQL"), (1060, "radio-engine"), (1300, "MinIO"),
             (1520, "Redis"), (1740, "Icecast"), (1960, "Слушатель")]
    msgs4 = [
        ("Владелец", "web-frontend", "Выбрать плейлист, «В эфир»", -22),
        ("web-frontend", "control-plane", "POST /stations/:id/start", -22),
        ("control-plane", "PostgreSQL", "desiredState = on_air", -22),
        ("control-plane", "radio-engine", "PUT /v1/stations/:id", -22),
        ("radio-engine", "control-plane", "200/201", -22),
        ("control-plane", "radio-engine", "PUT .../queue revision=1", -22),
        ("control-plane", "radio-engine", "POST .../play", -22),
        ("radio-engine", "MinIO", "GetObject → кеш", -22),
        ("radio-engine", "radio-engine", "decode → PCM → mixer → MP3", -22),
        ("radio-engine", "Icecast", "HTTP PUT /stations/{id}.mp3", -22),
        ("radio-engine", "Redis", "XADD station.started / track.started", -22),
        ("control-plane", "Redis", "XREAD → EngineEvent", -22),
        ("control-plane", "web-frontend", "WS runtime {playing, currentTrack}", -22),
        ("Слушатель", "Icecast", "GET /stations/{id}.mp3", -22),
        ("Icecast", "Слушатель", "MP3: M83 — Midnight City", -22),
    ]
    draw_sequence("sequence-start-stream.png", "D4. US-4 — успешный запуск эфира", cols4, msgs4,
                  width=2100, height=1420)

    cols5 = [(140, "Владелец"), (440, "web-frontend"), (740, "control-plane"),
             (1040, "PostgreSQL"), (1340, "radio-engine")]
    msgs5 = [
        ("Владелец", "web-frontend", "Нажать «В эфир»", -22),
        ("web-frontend", "control-plane", "POST /stations/:id/start", -22),
        ("control-plane", "PostgreSQL", "ensureStationOwner()", -22),
        ("control-plane", "PostgreSQL", "activePlaylist / schedule", -22),
        ("PostgreSQL", "control-plane", "null", -22),
        ("control-plane", "web-frontend", "400 NO_ACTIVE_PLAYLIST", -22),
        ("web-frontend", "Владелец", "«Select playlist before start»", -22),
    ]
    draw_sequence("sequence-start-error.png", "D5. US-4b — ошибка запуска эфира", cols5, msgs5,
                  notes=[(560, 780, 900, 60, "desiredState не меняется; вызовы /v1/* отсутствуют")],
                  width=1500, height=920)


# ---------------- D6: classes ----------------
def render_classes():
    img, d = canvas(1600, 1000, "D6. Структура: сущности предметной области")
    node(d, 80, 110, 280, 170,
         "User\n────────\nid : UUID\nemail : string\ndisplayName : string\nroles : Role[]\npermissions : Permission[]",
         PALE, BLUE, "rect", F16)
    node(d, 520, 90, 340, 250,
         "Station\n────────\nid : UUID\nownerId : UUID\nslug : string\nmount : string\ndesiredState : idle/on_air/stopped\nactivePlaylistId : UUID\nqueueRevision : int\nruntimeSnapshot : JSON",
         PALE, BLUE, "rect", F16)
    node(d, 80, 440, 280, 190,
         "Playlist\n────────\nid : UUID\nstationId : UUID\nname : string\ndeletedAt : datetime",
         PALE, BLUE, "rect", F16)
    node(d, 520, 470, 320, 230,
         "Track\n────────\nid : UUID\nplaylistId : UUID\nposition : int\ntitle : string\nartist : string\ndurationMs : int\nobjectKey : string",
         PALE, BLUE, "rect", F16)
    node(d, 1050, 250, 360, 260,
         "Announcement\n────────\nid : UUID\nstationId : UUID\nkind : uploaded_audio/tts\nstatus : queued/generating/ready/failed/sent\ncommandId : string\nobjectKey : string",
         PALE_ORANGE, ORANGE, "rect", F16)
    arrow(d, 360, 195, 520, 195, "владеет 1…*")
    arrow(d, 690, 340, 220, 440, "содержит 1…*")
    arrow(d, 860, 250, 1050, 320, "содержит 1…*")
    arrow(d, 700, 340, 700, 470, "содержит 1…*")
    save(img, "class-domain.png")


# ---------------- D7: states ----------------
def render_states():
    img, d = canvas(1500, 900, "D7. Состояния Announcement (FR-7, US-7)")
    node(d, 60, 380, 120, 60, "[*]", "#f3f4f6", GREY, "round", F16)
    node(d, 250, 370, 220, 80, "queued", PALE, BLUE, "round", F16B)
    node(d, 560, 180, 250, 80, "generating", PALE_ORANGE, ORANGE, "round")
    node(d, 560, 560, 250, 80, "ready", PALE_GREEN, GREEN, "round")
    node(d, 960, 560, 220, 80, "sent", PALE_GREEN, GREEN, "round")
    node(d, 960, 180, 220, 80, "failed", "#ffebee", "#c62828", "round")
    node(d, 1300, 560, 120, 60, "[*]", "#f3f4f6", GREY, "round")
    arrow(d, 180, 410, 250, 410, "новое")
    arrow(d, 360, 370, 580, 260, "XADD tts.requests")
    arrow(d, 360, 430, 580, 600, "uploaded_audio")
    arrow(d, 810, 260, 960, 260, "tts.events failed")
    arrow(d, 685, 260, 685, 560, "tts.events ready")
    arrow(d, 810, 600, 960, 600, "202 queued=true")
    arrow(d, 1070, 560, 1070, 260, "ошибка", ORANGE)
    arrow(d, 1180, 600, 1300, 600, "finished")
    arrow(d, 1080, 260, 1300, 600, "", "#c62828")
    arrow(d, 590, 450, 300, 560, "повтор commandId", GREY)
    save(img, "state-announcement.png")


if __name__ == "__main__":
    render_context()
    render_activity()
    render_usecase()
    render_sequences()
    render_classes()
    render_states()
