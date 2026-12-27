# -*- coding: utf-8 -*-
# content_bot.py — автопубликация + выбор стартового поста.
# Свой токен (CONTENT_BOT_TOKEN), polling не конфликтует с вебхуком main.py.

import os
import sys
import json
import time
import threading
import logging
from datetime import datetime

import requests
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s - %(levelname)s - %(message)s",
                    stream=sys.stdout)
log = logging.getLogger("content")

BOT_TOKEN = os.environ.get("CONTENT_BOT_TOKEN", "").strip()
CHANNEL_ID = os.environ.get("CHANNEL_ID", "").strip()
DATA_DIR = os.environ.get("DATA_DIR", ".").strip()
PUBLISH_ON_START = os.environ.get("PUBLISH_ON_START", "0").strip() == "1"
TZ_NAME = os.environ.get("TZ_NAME", "Europe/Moscow").strip()
START_FROM = os.environ.get("CONTENT_START_FROM", "").strip()
ENABLE_COMMANDS = os.environ.get("ENABLE_COMMANDS", "1").strip() != "0"
STATE_CHAT_ID = os.environ.get("STATE_CHAT_ID", "").strip()

ADMIN_IDS = set()
for _p in os.environ.get("ADMIN_IDS", "").replace(";", ",").split(","):
    _p = _p.strip()
    if _p.isdigit():
        ADMIN_IDS.add(int(_p))

POST_TIMES = ["09:00", "14:00", "20:00"]
STATE_FILE = os.path.join(DATA_DIR, "content_state.json")
API = "https://api.telegram.org/bot%s/%s"
_lock = threading.Lock()

try:
    from content_library import POSTS as CONTENT_LIBRARY
except Exception:
    CONTENT_LIBRARY = [
        {"id": "edu_001", "text": "🌸 Цикл состоит из 4 фаз: менструация, фолликулярная, овуляция, лютеиновая. Каждая влияет на энергию, настроение и либидо.\n\nОтслеживать свой ритм → @bloomcalendarbot"},
        {"id": "edu_002", "text": "📅 Длина цикла 21–35 дней — это норма. 28 дней — среднее, а не обязательный стандарт. Отметь минимум 3 цикла, чтобы увидеть свой ритм.\n\nОтслеживать → @bloomcalendarbot"},
        {"id": "partner_001", "text": "💞 Совет партнёру: за 5–7 дней до менструации прогестерон растёт, энергия падает. Ей нужны тепло, вкусное, объятия. Не спорь по мелочам.\n\nРежим заботы → @bloomcalendarbot"},
        {"id": "partner_002", "text": "✨ Овуляция — пик цикла: эстроген на максимуме, энергии и обаяния больше всего. Лучшее время для свиданий и важных разговоров.\n\nПодключить партнёра → @bloomcalendarbot"},
        {"id": "edu_003", "text": "🍂 ПМС — это не капризы, это биохимия. Серотонин падает, магний расходуется быстрее. Раздражительность и тяга к сладкому — физиология.\n\nОтмечать симптомы → @bloomcalendarbot"},
        {"id": "partner_003", "text": "🛍️ Чек-лист партнёру на дни менструации: тёмный шоколад, имбирный чай, грелка, плед и взять на себя посуду. И просто обнять.\n\nПолные подсказки → @bloomcalendarbot"},
    ]


def _state_defaults(d):
    if not isinstance(d, dict):
        return None
    d.setdefault("sent_ids", [])
    d.setdefault("paused", False)
    d.setdefault("last_sent", None)
    return d


def tg_read_state():
    if not STATE_CHAT_ID or not BOT_TOKEN:
        return None
    try:
        res = tg("getChat", {"chat_id": STATE_CHAT_ID})
        if not res.get("ok"):
            return None
        pin = (res.get("result") or {}).get("pinned_message") or {}
        txt = pin.get("text") or ""
        if not txt.startswith("{"):
            return None
        return _state_defaults(json.loads(txt))
    except Exception:
        return None


def tg_write_state(state):
    if not STATE_CHAT_ID or not BOT_TOKEN:
        return
    try:
        text = json.dumps(state, ensure_ascii=False)
        res = tg("sendMessage", {"chat_id": STATE_CHAT_ID, "text": text,
                                 "disable_notification": True})
        if res.get("ok"):
            mid = res["result"]["message_id"]
            tg("pinChatMessage", {"chat_id": STATE_CHAT_ID, "message_id": mid,
                                  "disable_notification": True})
    except Exception as e:
        log.error("tg_write_state: %s", e)


def load_state():
    # 1) локальный файл (быстро)
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            d = _state_defaults(json.load(f))
        if d and d["sent_ids"]:
            return d
    except Exception:
        pass
    # 2) закреплённое сообщение в Telegram (переживает редеплой)
    d = tg_read_state()
    if d:
        log.info("Состояние восстановлено из Telegram: %d постов", len(d["sent_ids"]))
        return d
    return {"sent_ids": [], "paused": False, "last_sent": None}


def save_state(state):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log.error("Не удалось сохранить состояние локально: %s", e)
    tg_write_state(state)


def tg(method, payload=None, timeout=30):
    try:
        r = requests.post(API % (BOT_TOKEN, method), json=payload or {}, timeout=timeout)
        try:
            return r.json()
        except Exception:
            return {"ok": False, "description": r.text}
    except Exception as e:
        return {"ok": False, "description": str(e)}


def next_post(state):
    sent = set(state["sent_ids"])
    for item in CONTENT_LIBRARY:
        if item["id"] not in sent:
            return item
    return None


def next_index(state):
    sent = set(state["sent_ids"])
    for i, item in enumerate(CONTENT_LIBRARY):
        if item["id"] not in sent:
            return i
    return len(CONTENT_LIBRARY)


def find_index(query):
    q = str(query).strip()
    if q.isdigit():
        n = int(q)
        if 1 <= n <= len(CONTENT_LIBRARY):
            return n - 1
    for i, item in enumerate(CONTENT_LIBRARY):
        if item["id"] == q:
            return i
    return None


def jump_to(idx):
    with _lock:
        st = load_state()
        st["sent_ids"] = [p["id"] for p in CONTENT_LIBRARY[:idx]]
        save_state(st)
    return CONTENT_LIBRARY[idx]


def publish(force=False):
    if not BOT_TOKEN:
        return False, "CONTENT_BOT_TOKEN не задан"
    if not CHANNEL_ID:
        return False, "CHANNEL_ID не задан"
    with _lock:
        state = load_state()
        if state["paused"] and not force:
            return False, "Автопостинг на паузе (/resume)"
        post = next_post(state)
        if post is None:
            log.info("Все посты опубликованы — новый круг")
            state["sent_ids"] = []
            post = CONTENT_LIBRARY[0]
        res = tg("sendMessage", {"chat_id": CHANNEL_ID, "text": post["text"]})
        if res.get("ok"):
            state["sent_ids"].append(post["id"])
            state["last_sent"] = datetime.now().isoformat(timespec="seconds")
            save_state(state)
            log.info("Опубликовано: %s", post["id"])
            return True, post["id"]
        return False, str(res.get("description"))


def reply(chat_id, text):
    for i in range(0, len(text), 3800):
        tg("sendMessage", {"chat_id": chat_id, "text": text[i:i + 3800]})


HELP = (
    "🤖 Контент-бот Bloom\n\n"
    "/publish — опубликовать следующий пост сейчас\n"
    "/jump N — начать с поста N (1–%d) или по id\n"
    "/next — какой пост уйдёт следующим\n"
    "/preview — показать следующий пост без публикации\n"
    "/list — список постов и их статус\n"
    "/stats — статистика, позиция и подсказка для редеплоя\n"
    "/pause — остановить автопостинг\n"
    "/resume — возобновить автопостинг\n"
    "/reset — начать библиотеку с первого поста\n"
    "/help — эта справка\n\n"
    "Чтобы позиция сохранялась после редеплоя, задай в Railway переменную "
    "CONTENT_START_FROM = номер поста. Бот при старте сам прыгнет на неё, если состояние пустое."
) % len(CONTENT_LIBRARY)


def handle_message(msg):
    chat = (msg.get("chat") or {}).get("id")
    uid = (msg.get("from") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if not chat or not text.startswith("/"):
        return
    parts = text.split()
    cmd = parts[0].split("@")[0].lower()
    arg = parts[1] if len(parts) > 1 else ""
    write_cmds = ("/publish", "/pause", "/resume", "/reset", "/jump")

    if cmd in write_cmds and uid not in ADMIN_IDS:
        reply(chat, "⛔ Команда только для администратора. Добавь свой Telegram ID в ADMIN_IDS в Railway.")
        return

    if cmd in ("/start", "/help"):
        reply(chat, HELP)
        return

    if cmd == "/publish":
        ok, info = publish(force=True)
        reply(chat, ("✅ Опубликовано: " + info) if ok else ("❌ Не опубликовано: " + info))
        return

    if cmd == "/jump":
        if not arg:
            reply(chat, "Использование: /jump 57  или  /jump edu_010\nДиапазон: 1–%d" % len(CONTENT_LIBRARY))
            return
        idx = find_index(arg)
        if idx is None:
            reply(chat, "Не нашёл пост «%s». Число 1–%d или точный id из /list." % (arg, len(CONTENT_LIBRARY)))
            return
        post = jump_to(idx)
        reply(chat,
              "⏭ Позиция: пост %d/%d (%s).\nСледующим уйдёт он.\n\n"
              "Чтобы после редеплоя стартовать отсюда, поставь в Railway:\n"
              "CONTENT_START_FROM = %d" % (idx + 1, len(CONTENT_LIBRARY), post["id"], idx + 1))
        return

    if cmd == "/next":
        with _lock:
            st = load_state()
        i = next_index(st)
        if i >= len(CONTENT_LIBRARY):
            reply(chat, "Все посты опубликованы. Следующий круг начнётся с поста 1. /reset — сбросить сейчас.")
        else:
            p = CONTENT_LIBRARY[i]
            reply(chat, "➡️ Следующий: пост %d/%d (%s)\n\n%s\n\nДля редеплоя: CONTENT_START_FROM = %d"
                  % (i + 1, len(CONTENT_LIBRARY), p["id"], p["text"], i + 1))
        return

    if cmd == "/preview":
        with _lock:
            st = load_state()
        post = next_post(st)
        if post is None:
            reply(chat, "Все посты опубликованы. /reset — начать заново.")
        else:
            reply(chat, "👀 Следующий пост (" + post["id"] + "):\n\n" + post["text"])
        return

    if cmd == "/list":
        with _lock:
            st = load_state()
        sent = set(st["sent_ids"])
        lines = ["📝 Библиотека постов:\n"]
        for item in CONTENT_LIBRARY:
            mark = "✅" if item["id"] in sent else "⏳"
            first = item["text"].split("\n")[0]
            if len(first) > 60:
                first = first[:60] + "…"
            lines.append(mark + " " + item["id"] + " — " + first)
        reply(chat, "\n".join(lines))
        return

    if cmd == "/stats":
        with _lock:
            st = load_state()
        total = len(CONTENT_LIBRARY)
        done = len(st["sent_ids"])
        i = next_index(st)
        status = "⏸ на паузе" if st["paused"] else "▶️ работает"
        nxt = ("пост %d/%d (%s)" % (i + 1, total, CONTENT_LIBRARY[i]["id"])) if i < total else "все опубликованы"
        rec = i + 1 if i < total else 1
        reply(chat,
              "📊 Статистика\n\n"
              "Канал: " + (CHANNEL_ID or "не задан") + "\n"
              "Постов в библиотеке: " + str(total) + "\n"
              "Опубликовано: " + str(done) + "\n"
              "Осталось: " + str(max(0, total - done)) + "\n"
              "Следующий: " + nxt + "\n"
              "Последний пост: " + str(st["last_sent"] or "—") + "\n"
              "Расписание: " + ", ".join(POST_TIMES) + " (" + TZ_NAME + ")\n"
              "Статус: " + status + "\n\n"
              "Чтобы после редеплоя продолжить с этого места:\n"
              "CONTENT_START_FROM = " + str(rec))
        return

    if cmd == "/pause":
        with _lock:
            st = load_state()
            st["paused"] = True
            save_state(st)
        reply(chat, "⏸ Автопостинг остановлен. /resume — возобновить.")
        return

    if cmd == "/resume":
        with _lock:
            st = load_state()
            st["paused"] = False
            save_state(st)
        reply(chat, "▶️ Автопостинг возобновлён.")
        return

    if cmd == "/reset":
        with _lock:
            st = load_state()
            st["sent_ids"] = []
            save_state(st)
        reply(chat, "↩️ Список сброшен. Следующим уйдёт первый пост библиотеки.")
        return

    reply(chat, "Не знаю такой команды 🤍\n\n" + HELP)


def poll_loop():
    if not BOT_TOKEN:
        log.error("CONTENT_BOT_TOKEN не задан — команды работать не будут")
        return
    me = tg("getMe")
    if me.get("ok"):
        log.info("Контент-бот: @%s", me["result"].get("username"))
    else:
        log.error("Токен контент-бота невалиден: %s", me.get("description"))
        return
    tg("deleteWebhook", {"drop_pending_updates": False})
    offset = None
    log.info("Приём команд включён")
    while True:
        payload = {"timeout": 25, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        res = tg("getUpdates", payload, timeout=40)
        if not res.get("ok"):
            desc = str(res.get("description"))
            log.error("getUpdates: %s", desc)
            time.sleep(10 if "Conflict" in desc else 5)
            continue
        for update in res.get("result", []):
            offset = update["update_id"] + 1
            try:
                handle_message(update.get("message") or {})
            except Exception as e:
                log.error("Ошибка обработчика: %s", e)


def seed_from_env():
    if not START_FROM:
        return
    with _lock:
        st = load_state()
        if st["sent_ids"]:
            log.info("Состояние найдено (%d постов) — CONTENT_START_FROM игнорируется", len(st["sent_ids"]))
            return
    idx = find_index(START_FROM)
    if idx is None:
        log.warning("CONTENT_START_FROM=%s не распознан (нужно 1–%d или id)", START_FROM, len(CONTENT_LIBRARY))
        return
    post = jump_to(idx)
    log.info("Старт с поста %d/%d (%s) по CONTENT_START_FROM", idx + 1, len(CONTENT_LIBRARY), post["id"])


def main():
    log.info("=== content_bot запускается ===")
    log.info("Канал: %s", CHANNEL_ID or "НЕ ЗАДАН")
    log.info("Токен: %s", ("***" + BOT_TOKEN[-6:]) if BOT_TOKEN else "НЕ ЗАДАН")
    log.info("Админы: %s", sorted(ADMIN_IDS) if ADMIN_IDS else "НЕ ЗАДАНЫ")
    log.info("Постов в библиотеке: %s", len(CONTENT_LIBRARY))
    log.info("CONTENT_START_FROM: %s", START_FROM or "не задан")

    seed_from_env()

    if PUBLISH_ON_START:
        log.info("PUBLISH_ON_START=1 — публикую сразу")
        publish(force=True)

    scheduler = BackgroundScheduler(timezone=TZ_NAME)
    for t in POST_TIMES:
        hour, minute = t.split(":")
        scheduler.add_job(
            publish,
            CronTrigger(hour=int(hour), minute=int(minute), timezone=TZ_NAME),
            id="publish_" + t.replace(":", "_"),
            replace_existing=True,
        )
    scheduler.start()
    log.info("Планировщик запущен: %s (%s)", POST_TIMES, TZ_NAME)

    if ENABLE_COMMANDS:
        threading.Thread(target=poll_loop, daemon=True).start()
    else:
        log.info("ENABLE_COMMANDS=0 — приём команд выключен")

    try:
        while True:
            time.sleep(60)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        log.info("content_bot остановлен")


if __name__ == "__main__":
    main()