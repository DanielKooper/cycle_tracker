# -*- coding: utf-8 -*-
"""
persist.py — бесплатное постоянное хранилище для SQLite-файла Bloom.
Бэкенд выбирается автоматически:
  1) Upstash Redis REST — UPSTASH_URL + UPSTASH_TOKEN
  2) Telegram-канал     — STORAGE_CHAT_ID (бот — админ с правом закрепления и удаления)
  3) иначе локальный файл (на Render /tmp — только до редеплоя)
"""

import os
import json
import time
import base64
import hashlib
import logging
import threading
import urllib.request
import urllib.error

log = logging.getLogger("persist")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
UP_URL = os.environ.get("UPSTASH_URL", "").strip().rstrip("/")
UP_TOKEN = os.environ.get("UPSTASH_TOKEN", "").strip()
CHAT = os.environ.get("STORAGE_CHAT_ID", "").strip()
KEY = os.environ.get("STORAGE_KEY", "bloom:db").strip()
CHUNK = 400000

_timer = None
_lock = threading.Lock()
_last_hash = None
READY = True
BACKEND = "upstash" if (UP_URL and UP_TOKEN) else ("telegram" if (CHAT and BOT_TOKEN) else "local")


def _http(req, timeout=60):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except Exception:
            return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _up(cmd):
    req = urllib.request.Request(
        UP_URL, data=json.dumps(cmd).encode(),
        headers={"Authorization": "Bearer " + UP_TOKEN, "Content-Type": "application/json"})
    return _http(req)


def _tg(method, payload=None, files=None, timeout=90):
    url = "https://api.telegram.org/bot%s/%s" % (BOT_TOKEN, method)
    if files:
        b = "----bloom%d" % int(time.time() * 1000)
        body = b""
        for k, v in (payload or {}).items():
            body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode()
        for k, (fn, data, mime) in files.items():
            body += ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
                     'Content-Type: %s\r\n\r\n' % (b, k, fn, mime)).encode()
            body += data + b"\r\n"
        body += ("--%s--\r\n" % b).encode()
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "multipart/form-data; boundary=" + b})
    else:
        req = urllib.request.Request(url, data=json.dumps(payload or {}).encode(),
                                     headers={"Content-Type": "application/json"})
    return _http(req, timeout)


def _tg_download(file_id):
    r = _tg("getFile", {"file_id": file_id})
    if not r.get("ok"):
        return None
    url = "https://api.telegram.org/file/bot%s/%s" % (BOT_TOKEN, r["result"]["file_path"])
    try:
        with urllib.request.urlopen(url, timeout=90) as resp:
            return resp.read()
    except Exception:
        return None


def restore(path):
    """Скачать базу ДО создания таблиц. Возвращает True, если работать безопасно."""
    global READY, _last_hash
    if BACKEND == "local":
        log.warning("Хранилище локальное (%s) — данные сотрутся при редеплое. "
                    "Задай UPSTASH_URL+UPSTASH_TOKEN или STORAGE_CHAT_ID.", path)
        READY = True
        return True
    data = None
    try:
        if BACKEND == "upstash":
            meta = _up(["GET", KEY + ":meta"]).get("result")
            if meta:
                n = int(json.loads(meta)["n"])
                parts = []
                for i in range(n):
                    r = _up(["GET", "%s:%d" % (KEY, i)]).get("result")
                    if r is None:
                        raise ValueError("потеряна часть %d" % i)
                    parts.append(r)
                data = base64.b64decode("".join(parts))
        else:
            info = _tg("getChat", {"chat_id": CHAT})
            pin = (info.get("result") or {}).get("pinned_message") or {}
            doc = pin.get("document") or {}
            if doc.get("file_id"):
                data = _tg_download(doc["file_id"])
        if data:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            _last_hash = hashlib.sha256(data).hexdigest()
            log.info("База восстановлена из %s: %d байт", BACKEND, len(data))
        else:
            log.info("В %s пока нет базы — начинаем с чистой", BACKEND)
        READY = True
        return True
    except Exception as e:
        READY = False
        log.error("НЕ удалось восстановить базу из %s: %s. "
                  "Запись в облако отключена, чтобы не затереть данные.", BACKEND, e)
        return False


def backup(path):
    global _last_hash
    if BACKEND == "local" or not READY:
        return False
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except Exception:
        return False
    h = hashlib.sha256(raw).hexdigest()
    if h == _last_hash:
        return True
    b64 = base64.b64encode(raw).decode()
    try:
        if BACKEND == "upstash":
            parts = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)] or [""]
            old = _up(["GET", KEY + ":meta"]).get("result")
            old_n = int(json.loads(old)["n"]) if old else 0
            for i, p in enumerate(parts):
                r = _up(["SET", "%s:%d" % (KEY, i), p])
                if r.get("error"):
                    raise ValueError(r["error"])
            for i in range(len(parts), old_n):
                _up(["DEL", "%s:%d" % (KEY, i)])
            _up(["SET", KEY + ":meta", json.dumps({"n": len(parts), "t": int(time.time())})])
        else:
            info = _tg("getChat", {"chat_id": CHAT})
            pin = (info.get("result") or {}).get("pinned_message") or {}
            old_id = pin.get("message_id")
            sent = _tg("sendDocument",
                       {"chat_id": CHAT, "caption": "Bloom vault · %s" % time.strftime("%Y-%m-%d %H:%M"),
                        "disable_notification": "true"},
                       {"document": ("bloom.db", raw, "application/octet-stream")})
            if not sent.get("ok"):
                raise ValueError(sent.get("description"))
            mid = sent["result"]["message_id"]
            _tg("pinChatMessage", {"chat_id": CHAT, "message_id": mid, "disable_notification": True})
            if old_id and old_id != mid:
                _tg("deleteMessage", {"chat_id": CHAT, "message_id": old_id})
        _last_hash = h
        log.info("База сохранена в %s (%d байт)", BACKEND, len(raw))
        return True
    except Exception as e:
        log.error("Не удалось сохранить базу в %s: %s", BACKEND, e)
        return False


def touch(path, delay=3.0):
    """Отложенное сохранение — несколько записей подряд дают одну выгрузку."""
    global _timer
    if BACKEND == "local" or not READY:
        return
    with _lock:
        if _timer:
            _timer.cancel()
        _timer = threading.Timer(delay, backup, args=(path,))
        _timer.daemon = True
        _timer.start()


def status():
    return {"backend": BACKEND, "ready": READY,
            "persistent": BACKEND != "local", "last_saved": bool(_last_hash)}