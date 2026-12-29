# -*- coding: utf-8 -*-
# Bloom v5 — шифрованное хранилище по аккаунту, живая синхронизация, Stars, админ-команды.
# Start: python main.py   (или gunicorn -w 1 -b 0.0.0.0:$PORT main:app)

import os, json, hmac, time, base64, hashlib, sqlite3, secrets, threading
import urllib.request, urllib.error, urllib.parse
from contextlib import contextmanager

from flask import Flask, request, jsonify, send_from_directory, abort
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import persist

BUILD = "bloom-5"
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
HOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "bloom-hook").strip()
CHANNEL_URL = os.environ.get("CHANNEL_URL", "").strip()
DATA_DIR = os.environ.get("DATA_DIR", ".").strip()
VAULT_SECRET = (os.environ.get("VAULT_SECRET", "").strip() or BOT_TOKEN)
DB_PATH = os.path.join(DATA_DIR, "bloom.db")

OWNER_ID = int(os.environ.get("OWNER_ID", "0") or 0)
ADMINS = {OWNER_ID} if OWNER_ID else set()
for _p in os.environ.get("ADMIN_IDS", "").replace(";", ",").split(","):
    _p = _p.strip()
    if _p.isdigit():
        ADMINS.add(int(_p))

PACKS = {
    "analytics": {"emoji": "📊", "title": "Глубокая аналитика", "desc": "Фазы, ПМС, ББТ-инсайты", "stars": 50},
    "care":      {"emoji": "💞", "title": "Забота+", "desc": "Расширенные советы партнёру", "stars": 75},
    "pdf":       {"emoji": "📥", "title": "PDF-отчёт", "desc": "Отчёт для врача", "stars": 30},
    "all":       {"emoji": "👑", "title": "Всё навсегда", "desc": "Все функции Plus", "stars": 149},
}
LANGS = {"ru": "Русский", "en": "English", "uk": "Українська"}
TEXT = {
    "ru": {
        "start": "Привет! Я <b>Bloom</b> 🌸\nТрекер цикла, фертильности и близости.\n\nДанные шифруются и привязаны к твоему Telegram-аккаунту — открой Bloom с любого устройства, всё на месте.\nЖми кнопку ниже 👇",
        "help": "🌸 <b>Команды</b>\n\n/start — открыть приложение\n/plus — дополнения за ⭐\n/care — советы партнёру\n/privacy — приватность\n/language — язык\n/refund — возврат покупки\n/version — версия\n\nBloom не заменяет консультацию врача.",
        "plus": "👑 <b>Bloom Plus</b>\n\nПокупка внутри приложения за Telegram Stars ⭐",
        "care": "💞 <b>Как поддержать</b>\n\n• Менструация: тепло, отдых, вкусное, меньше нагрузки.\n• Фолликулярная: свидания, идеи, активность.\n• Овуляция: романтика и важные разговоры.\n• Лютеиновая: терпение, еда, объятия.\n• Задержка: не нагнетай, будь рядом.\n\nВ приложении советы точнее — по фазе цикла.",
        "privacy": "🔒 <b>Приватность</b>\n\n• Записи шифруются AES-256-GCM и привязаны к твоему аккаунту.\n• Ключ выводится из секрета сервера и твоего ID — без них данные не читаются.\n• Партнёру уходит только снимок цикла: даты, фаза, советы. Интимные записи не передаются никогда.\n• Ссылку партнёра можно отозвать в любой момент.",
        "language": "Выбери язык:",
        "lang_set": "Язык изменён 🌸",
        "open": "🌸 Открыть Bloom",
        "plus_btn": "👑 Bloom Plus",
        "channel_btn": "📣 Наш канал",
        "unknown": "Не знаю такой команды 🤍 Напиши /help",
        "denied": "⛔ Эта команда только для владельца бота.",
        "paid": "✅ <b>Оплата получена!</b> Спасибо 💗\n\n{emoji} <b>{title}</b> открыт — вернись в Bloom 👑",
        "refund_none": "Нет покупок для возврата 🤍",
        "refund_ok": "✅ Возврат оформлен ⭐",
        "refund_err": "Не удалось оформить возврат 😔",
        "balance": "⭐ Баланс бота: <b>{amount}</b> Stars",
        "balance_err": "Не удалось получить баланс 😔",
        "period_soon": "🌸 Через {n} дн. ожидается менструация. Проверь запасы и планы 💗",
        "fertile": "💫 Сегодня начинается фертильное окно. Если беременность не в планах — контрацепция.",
        "pill": "💊 Пора принять таблетку. Отметь приём в Bloom.",
    },
    "en": {
        "start": "Hi! I am <b>Bloom</b> 🌸\nCycle, fertility and intimacy tracker.\n\nYour data is encrypted and tied to your Telegram account.\nTap below 👇",
        "help": "🌸 <b>Commands</b>\n\n/start — open app\n/plus — Star upgrades\n/care — partner tips\n/privacy — privacy\n/language — language\n/refund — refund\n/version — version",
        "plus": "👑 <b>Bloom Plus</b>\n\nPurchase inside the app with Telegram Stars ⭐",
        "care": "💞 <b>Support tips</b>\n\n• Period: warmth, rest, treats.\n• Follicular: dates, ideas.\n• Ovulation: romance.\n• Luteal: patience, food, hugs.\n• Late: stay close.",
        "privacy": "🔒 <b>Privacy</b>\n\n• AES-256-GCM encrypted, tied to your account.\n• Partner gets only a cycle snapshot.\n• Intimate records are never shared.\n• Revoke partner links anytime.",
        "language": "Choose language:",
        "lang_set": "Language updated 🌸",
        "open": "🌸 Open Bloom",
        "plus_btn": "👑 Bloom Plus",
        "channel_btn": "📣 Our channel",
        "unknown": "Unknown command 🤍 Try /help",
        "denied": "⛔ Owner-only command.",
        "paid": "✅ <b>Payment received!</b> {emoji} <b>{title}</b> unlocked 👑",
        "refund_none": "No purchases to refund 🤍",
        "refund_ok": "✅ Refund completed ⭐",
        "refund_err": "Refund failed 😔",
        "balance": "⭐ Bot balance: <b>{amount}</b> Stars",
        "balance_err": "Could not fetch balance 😔",
        "period_soon": "🌸 Period expected in {n} days 💗",
        "fertile": "💫 Fertile window starts today.",
        "pill": "💊 Time to take your pill.",
    },
    "uk": {
        "start": "Привіт! Я <b>Bloom</b> 🌸\nТрекер циклу, фертильності та близькості.\n\nДані шифруються і привʼязані до акаунта.\nНатисни нижче 👇",
        "help": "🌸 <b>Команди</b>\n\n/start — застосунок\n/plus — доповнення\n/care — поради\n/privacy — приватність\n/language — мова\n/refund — повернення\n/version — версія",
        "plus": "👑 <b>Bloom Plus</b>\n\nКупівля в застосунку за Stars ⭐",
        "care": "💞 <b>Поради</b>\n\n• Менструація: тепло, відпочинок.\n• Фолікулярна: побачення, ідеї.\n• Овуляція: романтика.\n• Лютеїнова: терпіння, обійми.\n• Затримка: будь поруч.",
        "privacy": "🔒 <b>Приватність</b>\n\n• AES-256-GCM, привʼязка до акаунта.\n• Партнеру лише знімок циклу.\n• Інтимні записи не передаються.\n• Посилання можна відкликати.",
        "language": "Обери мову:",
        "lang_set": "Мову змінено 🌸",
        "open": "🌸 Відкрити Bloom",
        "plus_btn": "👑 Bloom Plus",
        "channel_btn": "📣 Наш канал",
        "unknown": "Невідома команда 🤍 /help",
        "denied": "⛔ Лише для власника.",
        "paid": "✅ <b>Оплату отримано!</b> {emoji} <b>{title}</b> відкрито 👑",
        "refund_none": "Немає покупок 🤍",
        "refund_ok": "✅ Повернення оформлено ⭐",
        "refund_err": "Не вдалося повернути 😔",
        "balance": "⭐ Баланс: <b>{amount}</b> Stars",
        "balance_err": "Не вдалося отримати баланс 😔",
        "period_soon": "🌸 Менструація через {n} дн 💗",
        "fertile": "💫 Сьогодні починається фертильне вікно.",
        "pill": "💊 Час прийняти таблетку.",
    },
}

app = Flask(__name__, static_folder="webapp", static_url_path="")
_lock = threading.Lock()
LAST_ERROR = {"time": 0, "method": "", "description": ""}


@contextmanager
def db():
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    before = c.total_changes
    try:
        with c:
            yield c
        if c.total_changes != before:
            persist.touch(DB_PATH)
    finally:
        c.close()


def init_db():
    with _lock, db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(uid INTEGER PRIMARY KEY, vault TEXT, rev INTEGER DEFAULT 0, updated INTEGER, created INTEGER, lang TEXT DEFAULT 'ru');
        CREATE TABLE IF NOT EXISTS shares(token TEXT PRIMARY KEY, owner INTEGER, label TEXT, blob TEXT, updated INTEGER, active INTEGER DEFAULT 1, views INTEGER DEFAULT 0, created INTEGER);
        CREATE TABLE IF NOT EXISTS buys(uid INTEGER, pack TEXT, charge TEXT PRIMARY KEY, ts INTEGER);
        """)


import persist
from contextlib import contextmanager

persist.restore(DB_PATH)
init_db()


def key_for(scope):
    return hmac.new(VAULT_SECRET.encode(), ("bloom:" + str(scope)).encode(), hashlib.sha256).digest()


def enc(scope, obj):
    n = os.urandom(12)
    ct = AESGCM(key_for(scope)).encrypt(n, json.dumps(obj, ensure_ascii=False).encode(), None)
    return base64.b64encode(n + ct).decode()


def dec(scope, blob):
    raw = base64.b64decode(blob)
    return json.loads(AESGCM(key_for(scope)).decrypt(raw[:12], raw[12:], None))


def tg(method, payload=None):
    req = urllib.request.Request(
        "https://api.telegram.org/bot%s/%s" % (BOT_TOKEN, method),
        data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read())
        except Exception:
            body = {"ok": False, "description": str(e)}
        LAST_ERROR.update(time=int(time.time()), method=method, description=body.get("description", str(e)))
        return body
    except Exception as e:
        LAST_ERROR.update(time=int(time.time()), method=method, description=str(e))
        return {"ok": False, "description": str(e)}


def verify(init_data):
    if not BOT_TOKEN or not init_data:
        LAST_ERROR.update(time=int(time.time()), method="verify", description="нет BOT_TOKEN или initData")
        return None
    try:
        data = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        got = data.pop("hash", "")
        if not got:
            return None
        check = "\n".join("%s=%s" % (k, data[k]) for k in sorted(data))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, got):
            LAST_ERROR.update(time=int(time.time()), method="verify", description="подпись initData не совпала")
            return None
        if int(time.time()) - int(data.get("auth_date", "0")) > 172800:
            LAST_ERROR.update(time=int(time.time()), method="verify", description="сессия устарела")
            return None
        return json.loads(data.get("user", "{}"))
    except Exception as e:
        LAST_ERROR.update(time=int(time.time()), method="verify", description=str(e))
        return None


def lang_of(uid):
    with db() as c:
        r = c.execute("SELECT lang FROM users WHERE uid=?", (uid,)).fetchone()
    return (r["lang"] if r and r["lang"] else "ru")


def tr(uid, key, **kw):
    lang = lang_of(uid)
    t = TEXT.get(lang, TEXT["ru"]).get(key) or TEXT["ru"].get(key, key)
    return t.format(**kw) if kw else t


def norm_url(u):
    u = (u or "").strip().rstrip("/")
    if u.startswith("http://"):
        u = "https://" + u[7:]
    elif u and not u.startswith("https://"):
        u = "https://" + u
    return u


def app_url():
    return norm_url(WEBAPP_URL or request.headers.get("X-Forwarded-Host") or request.host)


def kb(uid):
    rows = [[{"text": tr(uid, "open"), "web_app": {"url": app_url()}}],
            [{"text": tr(uid, "plus_btn"), "callback_data": "plus"}]]
    if CHANNEL_URL.startswith("https://t.me/"):
        rows.append([{"text": tr(uid, "channel_btn"), "url": CHANNEL_URL}])
    return {"inline_keyboard": rows}


def send(chat, text, markup=None):
    p = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if markup:
        p["reply_markup"] = markup
    return tg("sendMessage", p)


def packs_of(uid):
    with db() as c:
        rows = c.execute("SELECT pack FROM buys WHERE uid=?", (uid,)).fetchall()
    return sorted({r["pack"] for r in rows})


# ═══════════ СТАТИКА ═══════════
@app.get("/")
def index():
    return send_from_directory("webapp", "index.html")


@app.get("/<path:p>")
def statics(p):
    if p.startswith("api/"):
        abort(404)
    return send_from_directory("webapp", p)


@app.after_request
def nocache(r):
    p = request.path
    if p == "/" or p.endswith((".html", ".js", ".css")) or p.startswith("/api/"):
        r.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        r.headers["Pragma"] = "no-cache"
        r.headers.pop("ETag", None)
        r.headers.pop("Last-Modified", None)
    return r


# ═══════════ ХРАНИЛИЩЕ ═══════════
@app.post("/api/vault/pull")
def vault_pull():
    b = request.get_json(silent=True) or {}
    u = verify(b.get("initData", ""))
    if not u:
        return jsonify(ok=False, error="auth", detail=LAST_ERROR["description"]), 401
    uid = int(u["id"])
    with db() as c:
        r = c.execute("SELECT vault,rev,updated FROM users WHERE uid=?", (uid,)).fetchone()
    if not r:
        return jsonify(ok=True, vault=None, rev=0, updated=0, packs=packs_of(uid), admin=uid in ADMINS)
    try:
        v = dec("u:%s" % uid, r["vault"])
    except Exception:
        return jsonify(ok=False, error="decrypt"), 500
    return jsonify(ok=True, vault=v, rev=r["rev"], updated=r["updated"], packs=packs_of(uid), admin=uid in ADMINS)


@app.post("/api/vault/push")
def vault_push():
    b = request.get_json(silent=True) or {}
    u = verify(b.get("initData", ""))
    if not u:
        return jsonify(ok=False, error="auth"), 401
    uid = int(u["id"])
    vault = b.get("vault")
    if not isinstance(vault, dict):
        return jsonify(ok=False, error="bad_vault"), 400
    base = int(b.get("rev") or 0)
    now = int(time.time())
    with _lock, db() as c:
        r = c.execute("SELECT vault,rev FROM users WHERE uid=?", (uid,)).fetchone()
        cur = r["rev"] if r else 0
        if r and base != cur:
            try:
                sv = dec("u:%s" % uid, r["vault"])
            except Exception:
                sv = None
            return jsonify(ok=False, error="conflict", rev=cur, vault=sv), 409
        blob = enc("u:%s" % uid, vault)
        if r:
            c.execute("UPDATE users SET vault=?,rev=?,updated=? WHERE uid=?", (blob, cur + 1, now, uid))
        else:
            c.execute("INSERT INTO users(uid,vault,rev,updated,created,lang) VALUES(?,?,?,?,?,?)",
                      (uid, blob, 1, now, now, "ru"))
        newrev = cur + 1
    return jsonify(ok=True, rev=newrev, updated=now)


SHARE_KEYS = {"n", "c", "p", "s", "L", "ph", "cd", "next", "fert", "ovu", "lib", "lang", "mode", "due", "tips"}


@app.post("/api/share/create")
def share_create():
    b = request.get_json(silent=True) or {}
    u = verify(b.get("initData", ""))
    if not u:
        return jsonify(ok=False, error="auth"), 401
    token = secrets.token_urlsafe(12)
    now = int(time.time())
    with _lock, db() as c:
        c.execute("INSERT INTO shares(token,owner,label,blob,updated,active,views,created) VALUES(?,?,?,?,?,1,0,?)",
                  (token, int(u["id"]), (b.get("label") or "Партнёр")[:40], "", now, now))
    return jsonify(ok=True, token=token)


@app.post("/api/share/publish")
def share_publish():
    b = request.get_json(silent=True) or {}
    u = verify(b.get("initData", ""))
    if not u:
        return jsonify(ok=False, error="auth"), 401
    token = (b.get("token") or "").strip()
    snap = b.get("snapshot") or {}
    if not isinstance(snap, dict) or not isinstance(snap.get("s"), list) or not snap["s"]:
        return jsonify(ok=False, error="bad_snapshot"), 400
    clean = {k: v for k, v in snap.items() if k in SHARE_KEYS}
    now = int(time.time())
    with _lock, db() as c:
        r = c.execute("SELECT owner,active FROM shares WHERE token=?", (token,)).fetchone()
        if not r or r["owner"] != int(u["id"]):
            return jsonify(ok=False, error="forbidden"), 403
        if not r["active"]:
            return jsonify(ok=False, error="revoked"), 410
        c.execute("UPDATE shares SET blob=?,updated=? WHERE token=?", (enc("s:" + token, clean), now, token))
    return jsonify(ok=True, updated=now)


@app.get("/api/share/get")
def share_get():
    token = (request.args.get("token") or "").strip()
    with _lock, db() as c:
        r = c.execute("SELECT blob,updated,active,label FROM shares WHERE token=?", (token,)).fetchone()
        if not r or not r["active"]:
            return jsonify(ok=False, error="not_found"), 404
        c.execute("UPDATE shares SET views=views+1 WHERE token=?", (token,))
    if not r["blob"]:
        return jsonify(ok=False, error="empty"), 404
    try:
        snap = dec("s:" + token, r["blob"])
    except Exception:
        return jsonify(ok=False, error="decrypt"), 500
    return jsonify(ok=True, snapshot=snap, updated=r["updated"])


@app.get("/api/share/list")
def share_list():
    u = verify(request.args.get("initData", ""))
    if not u:
        return jsonify(ok=False, error="auth"), 401
    with db() as c:
        rows = c.execute("SELECT token,label,updated,active,views,created FROM shares WHERE owner=? ORDER BY created DESC",
                         (int(u["id"]),)).fetchall()
    return jsonify(ok=True, items=[dict(r) for r in rows])


@app.post("/api/share/revoke")
def share_revoke():
    b = request.get_json(silent=True) or {}
    u = verify(b.get("initData", ""))
    if not u:
        return jsonify(ok=False, error="auth"), 401
    with _lock, db() as c:
        r = c.execute("SELECT owner FROM shares WHERE token=?", (b.get("token"),)).fetchone()
        if not r or r["owner"] != int(u["id"]):
            return jsonify(ok=False, error="forbidden"), 403
        c.execute("UPDATE shares SET active=0,blob='' WHERE token=?", (b.get("token"),))
    return jsonify(ok=True)


# ═══════════ ОПЛАТА ═══════════
@app.post("/api/invoice")
def invoice():
    b = request.get_json(silent=True) or {}
    u = verify(b.get("initData", ""))
    if not u:
        return jsonify(ok=False, error="auth", detail=LAST_ERROR["description"]), 401
    key = (b.get("pack") or "").strip()
    pack = PACKS.get(key)
    if not pack:
        return jsonify(ok=False, error="pack", have=sorted(PACKS)), 400
    res = tg("createInvoiceLink", {
        "title": "Bloom Plus · " + pack["title"], "description": pack["desc"],
        "payload": json.dumps({"p": key, "u": int(u["id"])}, separators=(",", ":")),
        "provider_token": "", "currency": "XTR",
        "prices": [{"label": pack["title"], "amount": pack["stars"]}]})
    if not res.get("ok"):
        return jsonify(ok=False, error="telegram", detail=res.get("description")), 502
    return jsonify(ok=True, link=res["result"])


@app.get("/api/me")
def me():
    u = verify(request.args.get("initData", ""))
    if not u:
        return jsonify(ok=False, error="auth"), 401
    return jsonify(ok=True, packs=packs_of(int(u["id"])), admin=int(u["id"]) in ADMINS, lang=lang_of(int(u["id"])))


# ═══════════ СЕРВИС ═══════════
@app.get("/api/health")
def health():
    st = persist.status()
    return jsonify(ok=True, status="alive", build=BUILD,
                   data_dir=DATA_DIR, persistent=st["persistent"],
                   storage=st["backend"], storage_ready=st["ready"])


@app.get("/api/config")
def config():
    return jsonify(ok=True, channel=CHANNEL_URL, build=BUILD)


@app.get("/api/version")
def version():
    p = os.path.join("webapp", "index.html")
    info = {"exists": os.path.exists(p), "bytes": 0, "v5": False, "period_end": False, "live_ring": False}
    try:
        src = open(p, encoding="utf-8").read()
        info.update(bytes=len(src), v5="Bloom v5" in src, period_end="endopen" in src, live_ring="ringFit" in src)
    except Exception as e:
        info["error"] = str(e)
    return jsonify(ok=True, build=BUILD, webapp_url=WEBAPP_URL, index=info, admins=sorted(ADMINS))


@app.get("/api/lasterror")
def lasterror():
    return jsonify(ok=True, last_error=LAST_ERROR)


@app.get("/api/setwebhook")
def setwebhook():
    if request.args.get("key") != HOOK_SECRET:
        return jsonify(ok=False, error="forbidden"), 403
    base = norm_url(os.environ.get("RENDER_EXTERNAL_URL", "") or WEBAPP_URL)
    if not base:
        return jsonify(ok=False, error="no_url"), 400
    url = base + "/api/telegram"
    res = tg("setWebhook", {"url": url, "secret_token": HOOK_SECRET,
                            "allowed_updates": ["message", "callback_query", "pre_checkout_query"]})
    menu = tg("setChatMenuButton", {"menu_button": {"type": "web_app", "text": "🌸 Bloom",
                                                    "web_app": {"url": norm_url(WEBAPP_URL or base)}}})
    return jsonify(ok=bool(res.get("ok")), url=url, telegram=res, menu=menu.get("ok"))


@app.get("/api/admin/stats")
def admin_stats():
    u = verify(request.args.get("initData", ""))
    if not u or int(u["id"]) not in ADMINS:
        return jsonify(ok=False, error="forbidden"), 403
    with db() as c:
        users = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        active = c.execute("SELECT COUNT(*) n FROM users WHERE updated>?", (int(time.time()) - 604800,)).fetchone()["n"]
        shares = c.execute("SELECT COUNT(*) n FROM shares WHERE active=1").fetchone()["n"]
        buys = c.execute("SELECT COUNT(*) n FROM buys").fetchone()["n"]
    return jsonify(ok=True, users=users, active=active, shares=shares, buys=buys)


# ═══════════ ВЕБХУК ═══════════
@app.post("/api/telegram")
def webhook():
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != HOOK_SECRET:
        return "forbidden", 403
    try:
        handle(request.get_json(silent=True) or {})
    except Exception as e:
        app.logger.error("webhook: %s", e)
    return "ok"


def handle(u):
    if "pre_checkout_query" in u:
        q = u["pre_checkout_query"]
        try:
            ok = json.loads(q["invoice_payload"])["p"] in PACKS
        except Exception:
            ok = False
        tg("answerPreCheckoutQuery", {"pre_checkout_query_id": q["id"], "ok": ok,
                                      **({} if ok else {"error_message": "Unknown product"})})
        return
    if "callback_query" in u:
        q = u["callback_query"]
        uid, chat = q["from"]["id"], q["message"]["chat"]["id"]
        tg("answerCallbackQuery", {"callback_query_id": q["id"]})
        d = q.get("data", "")
        if d == "plus":
            send(chat, tr(uid, "plus"), kb(uid))
        elif d.startswith("lang_"):
            code = d[5:]
            if code in LANGS:
                with _lock, db() as c:
                    c.execute("INSERT INTO users(uid,vault,rev,updated,created,lang) VALUES(?,?,?,?,?,?) "
                              "ON CONFLICT(uid) DO UPDATE SET lang=?",
                              (uid, "", 0, int(time.time()), int(time.time()), code, code))
            send(chat, tr(uid, "lang_set"), kb(uid))
        return

    m = u.get("message") or {}
    if not m:
        return
    chat, uid = m["chat"]["id"], (m.get("from") or {}).get("id", m["chat"]["id"])
    text = (m.get("text") or "").strip()

    if "successful_payment" in m:
        sp = m["successful_payment"]
        d = json.loads(sp["invoice_payload"])
        with _lock, db() as c:
            c.execute("INSERT OR IGNORE INTO buys(uid,pack,charge,ts) VALUES(?,?,?,?)",
                      (int(d["u"]), d["p"], sp["telegram_payment_charge_id"], int(time.time())))
        p = PACKS.get(d["p"], {})
        send(chat, tr(uid, "paid", emoji=p.get("emoji", "👑"), title=p.get("title", "Plus")))
        return

    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    arg = text[len(cmd):].strip() if cmd else ""
    owner_only = ("/balance", "/transactions", "/stats", "/broadcast")
    if cmd in owner_only and uid not in ADMINS:
        send(chat, tr(uid, "denied"))
        return

    if cmd == "/start":
        send(chat, tr(uid, "start"), kb(uid))
    elif cmd == "/help":
        send(chat, tr(uid, "help"), kb(uid))
    elif cmd == "/plus":
        send(chat, tr(uid, "plus"), kb(uid))
    elif cmd == "/care":
        send(chat, tr(uid, "care"), kb(uid))
    elif cmd == "/privacy":
        send(chat, tr(uid, "privacy"), kb(uid))
    elif cmd == "/language":
        send(chat, tr(uid, "language"),
             {"inline_keyboard": [[{"text": n, "callback_data": "lang_" + c}] for c, n in LANGS.items()]})
    elif cmd == "/version":
        v = version().get_json()
        i = v["index"]
        send(chat, "🧩 <b>%s</b>\nФайл v5: %s\nОкончание: %s\nЖивое кольцо: %s\nРазмер: %s байт" % (
            v["build"], "да" if i["v5"] else "НЕТ", "да" if i["period_end"] else "НЕТ",
            "да" if i["live_ring"] else "НЕТ", i["bytes"]))
    elif cmd == "/refund":
        with _lock, db() as c:
            r = c.execute("SELECT charge FROM buys WHERE uid=? ORDER BY ts DESC LIMIT 1", (uid,)).fetchone()
            if not r:
                send(chat, tr(uid, "refund_none"))
                return
            res = tg("refundStarPayment", {"user_id": int(uid), "telegram_payment_charge_id": r["charge"]})
            if res.get("ok"):
                c.execute("DELETE FROM buys WHERE charge=?", (r["charge"],))
        send(chat, tr(uid, "refund_ok" if res.get("ok") else "refund_err"))
    elif cmd == "/balance":
        r = tg("getMyStarBalance")
        send(chat, tr(uid, "balance", amount=r.get("result", {}).get("amount", 0)) if r.get("ok") else tr(uid, "balance_err"))
    elif cmd == "/transactions":
        r = tg("getStarTransactions", {"offset": 0, "limit": 10})
        items = r.get("result", {}).get("transactions", []) if r.get("ok") else []
        if not items:
            send(chat, "Операций нет 🤍")
        else:
            lines = ["🧾 <b>Операции</b>"]
            for t in items:
                lines.append("• %s — <b>%s ⭐</b>" % (time.strftime("%Y-%m-%d", time.gmtime(t.get("date", 0))), t.get("amount", "?")))
            send(chat, "\n".join(lines))
    elif cmd == "/stats":
        with db() as c:
            n = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            s = c.execute("SELECT COUNT(*) n FROM shares WHERE active=1").fetchone()["n"]
            b = c.execute("SELECT COUNT(*) n FROM buys").fetchone()["n"]
        send(chat, "📊 Пользователей: <b>%s</b>\nАктивных ссылок: <b>%s</b>\nПокупок: <b>%s</b>" % (n, s, b))
    elif cmd == "/broadcast":
        if not arg:
            send(chat, "Использование: /broadcast текст")
            return
        with db() as c:
            ids = [r["uid"] for r in c.execute("SELECT uid FROM users").fetchall()]
        okc = 0
        for i in ids:
            if tg("sendMessage", {"chat_id": i, "text": arg, "parse_mode": "HTML"}).get("ok"):
                okc += 1
            time.sleep(0.05)
        send(chat, "📣 Отправлено: %s/%s" % (okc, len(ids)))
    elif text:
        send(chat, tr(uid, "unknown"), kb(uid))


# ═══════════ НАПОМИНАНИЯ ═══════════
def reminders_loop():
    while True:
        time.sleep(60)
        try:
            with db() as c:
                rows = c.execute("SELECT uid,vault,rev FROM users").fetchall()
            for r in rows:
                try:
                    v = dec("u:%s" % r["uid"], r["vault"])
                except Exception:
                    continue
                s = v.get("settings") or {}
                rem = s.get("reminders") or {}
                if not rem:
                    continue
                off = int(s.get("tz", 180))
                lt = time.gmtime(time.time() + off * 60)
                ds = time.strftime("%Y-%m-%d", lt)
                hhmm = time.strftime("%H:%M", lt)
                meta = v.setdefault("meta", {})
                sent = meta.setdefault("sent", {})
                changed = False
                uid = r["uid"]

                def mark(k, msg):
                    nonlocal changed
                    if sent.get(k) != ds:
                        if tg("sendMessage", {"chat_id": uid, "text": msg, "parse_mode": "HTML"}).get("ok"):
                            sent[k] = ds
                            changed = True

                if rem.get("pill") and hhmm == (rem.get("pillTime") or "09:00"):
                    mark("pill", tr(uid, "pill"))
                per = sorted([p for p in (v.get("periods") or []) if p.get("start")], key=lambda x: x["start"])
                if per and (rem.get("period") or rem.get("fertile")):
                    last = per[-1]["start"]
                    cy = int(s.get("cycleLen") or 28)
                    y, mo, dd = map(int, last.split("-"))
                    base = time.mktime((y, mo, dd, 12, 0, 0, 0, 0, -1))
                    nowlt = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1))
                    cd = int((nowlt - base) // 86400) + 1
                    if rem.get("period") and cd == cy - 3:
                        mark("period", tr(uid, "period_soon", n=3))
                    if rem.get("fertile") and cd == cy - 18:
                        mark("fertile", tr(uid, "fertile"))
                if changed:
                    with _lock, db() as c:
                        cur = c.execute("SELECT rev FROM users WHERE uid=?", (uid,)).fetchone()
                        if cur and cur["rev"] == r["rev"]:
                            c.execute("UPDATE users SET vault=?,rev=?,updated=? WHERE uid=?",
                                      (enc("u:%s" % uid, v), cur["rev"] + 1, int(time.time()), uid))
        except Exception as e:
            app.logger.error("reminders: %s", e)


def keepalive_loop():
    base = norm_url(os.environ.get("RENDER_EXTERNAL_URL", ""))
    if not base:
        return
    while True:
        time.sleep(600)
        try:
            urllib.request.urlopen(base + "/api/health", timeout=20)
        except Exception:
            pass


threading.Thread(target=reminders_loop, daemon=True).start()
threading.Thread(target=keepalive_loop, daemon=True).start()

if os.environ.get("RUN_CONTENT", "0") == "1":
    def _content():
        try:
            import content_bot
            content_bot.main()
        except Exception as e:
            app.logger.error("content_bot: %s", e)
    threading.Thread(target=_content, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)), threaded=True)