"

import os, json, base64, time, threading, requests
import telebot
from telebot import types
from flask import Flask, request, jsonify

# ─────────────────────────── конфигурация ────────────────────────────

BOT_TOKEN = os.environ.get("8741034208:AAHdDIzEBbHzJJVIeubq82d9U5lvlxakXIU", "").strip()
GH_TOKEN  = os.environ.get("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", "").strip()
ADMIN_ID  = os.environ.get("8533402137", "").strip()

GH_OWNER, GH_REPO, GH_BRANCH, GH_PATH = "oplataboosty-byte", "catmod-status", "main", "status.json"

ADMIN_ID = int(ADMIN_ID) if ADMIN_ID.isdigit() else 0
GH_API = f"https://api.github.com/repos/{GH_OWNER}/{GH_REPO}/contents/{GH_PATH}"

# ═════════════════════ ЧАСТЬ 1: сервер сессий ════════════════════════

app = Flask(__name__)
_sessions = {}          # "nick|server" -> {nick, server, start, last}
TTL = 90                # сек без пульса => игрок ушёл


def prune():
    now = time.time()
    for k in [k for k, s in _sessions.items() if now - s["last"] > TTL]:
        _sessions.pop(k, None)


@app.route("/beat", methods=["POST"])
def beat():
    d = request.get_json(silent=True) or {}
    nick   = str(d.get("nick", ""))[:32].strip()
    server = str(d.get("server", ""))[:48].strip()
    if not nick:
        return jsonify({"ok": False}), 400
    key, now = f"{nick}|{server}", time.time()
    if key not in _sessions:
        _sessions[key] = {"nick": nick, "server": server, "start": now, "last": now}
    else:
        _sessions[key]["last"] = now
    return jsonify({"ok": True})


@app.route("/list", methods=["GET"])
def list_sessions():
    prune()
    now = time.time()
    out = [{"nick": s["nick"], "server": s["server"],
            "minutes": int((now - s["start"]) / 60)} for s in _sessions.values()]
    out.sort(key=lambda x: x["nick"].lower())
    return jsonify(out)


@app.route("/", methods=["GET"])
def health():
    prune()
    return jsonify({"ok": True, "active": len(_sessions)})


def run_server():
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port, threaded=True)


def local_sessions():
    """Список сессий напрямую из памяти — бот и сервер в одном процессе."""
    prune()
    now = time.time()
    out = [{"nick": s["nick"], "server": s["server"],
            "minutes": int((now - s["start"]) / 60)} for s in _sessions.values()]
    out.sort(key=lambda x: x["nick"].lower())
    return out


# ═════════════════════ ЧАСТЬ 2: Telegram-бот ════════════════════════

bot = telebot.TeleBot(BOT_TOKEN, parse_mode=None) if BOT_TOKEN else None

_last_msg = {}
def clean_send(chat_id, text, kb=None):
    old = _last_msg.get(chat_id)
    if old:
        try: bot.delete_message(chat_id, old)
        except Exception: pass
    m = bot.send_message(chat_id, text, reply_markup=kb)
    _last_msg[chat_id] = m.message_id
    return m


def gh_headers():
    return {"Authorization": f"Bearer {GH_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def read_status():
    try:
        r = requests.get(GH_API, headers=gh_headers(), params={"ref": GH_BRANCH}, timeout=15)
        if r.status_code == 404:
            return {"enabled": True, "min_version": 0, "reason": "", "notice": ""}, None
        r.raise_for_status()
        d = r.json()
        return json.loads(base64.b64decode(d["content"]).decode("utf-8")), d["sha"]
    except Exception as e:
        return {"_error": str(e)}, None


def write_status(status, sha):
    try:
        body = json.dumps(status, ensure_ascii=False, indent=2)
        payload = {"message": "catmod: update status",
                   "content": base64.b64encode(body.encode("utf-8")).decode("ascii"),
                   "branch": GH_BRANCH}
        if sha: payload["sha"] = sha
        r = requests.put(GH_API, headers=gh_headers(), data=json.dumps(payload), timeout=15)
        r.raise_for_status()
        return True, ""
    except Exception as e:
        return False, str(e)


def allowed(uid): return ADMIN_ID == 0 or uid == ADMIN_ID


def main_kb():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(types.InlineKeyboardButton("🔴 Выключить", callback_data="off"),
           types.InlineKeyboardButton("🟢 Включить",  callback_data="on"))
    kb.add(types.InlineKeyboardButton("👥 Кто играет", callback_data="who"),
           types.InlineKeyboardButton("📊 Статус",     callback_data="status"))
    kb.add(types.InlineKeyboardButton("✏️ Причина",    callback_data="reason"),
           types.InlineKeyboardButton("🔢 Мин.версия", callback_data="minver"))
    return kb


def menu_text():
    return ("🐈 CatMod — панель управления\n\n"
            "Мод раз в минуту читает файл статуса. Отсюда ты им управляешь.\n"
            "Собирается только ник и сервер, пароли не трогаются.")


def do_off(chat_id):
    st, sha = read_status()
    if "_error" in st:
        clean_send(chat_id, f"Ошибка чтения статуса:\n{st['_error']}", main_kb()); return
    st["enabled"] = False
    if not st.get("reason"): st["reason"] = "Технические работы"
    ok, err = write_status(st, sha)
    clean_send(chat_id,
               (f"🔴 Чит выключен.\nУ всех идёт отсчёт до выгрузки.\nПричина: {st['reason']}"
                if ok else f"Ошибка записи:\n{err}"), main_kb())


def do_on(chat_id):
    st, sha = read_status()
    if "_error" in st:
        clean_send(chat_id, f"Ошибка чтения статуса:\n{st['_error']}", main_kb()); return
    st["enabled"] = True
    ok, err = write_status(st, sha)
    clean_send(chat_id, "🟢 Чит включён." if ok else f"Ошибка записи:\n{err}", main_kb())


def show_status(chat_id):
    st, _ = read_status()
    if "_error" in st:
        clean_send(chat_id, f"Ошибка чтения:\n{st['_error']}", main_kb()); return
    en = st.get("enabled", True)
    clean_send(chat_id,
               (f"📊 Статус\n\nСостояние: {'🟢 включён' if en else '🔴 выключен'}\n"
                f"Мин. версия: {st.get('min_version', 0)}\n"
                f"Причина: {st.get('reason') or '—'}"), main_kb())


def show_sessions(chat_id):
    data = local_sessions()
    if not data:
        clean_send(chat_id, "👥 Сейчас никто не играет.", main_kb()); return
    lines = ["👥 Активные сессии:\n"]
    for i, s in enumerate(data[:40], 1):
        lines.append(f"{i}. {s['nick']} — {s['server']} ({s['minutes']} мин)")
    clean_send(chat_id, "\n".join(lines), main_kb())


if bot:
    @bot.message_handler(commands=["start", "menu"])
    def cmd_menu(m):
        if allowed(m.from_user.id): clean_send(m.chat.id, menu_text(), main_kb())

    @bot.message_handler(commands=["off"])
    def cmd_off(m):
        if allowed(m.from_user.id): do_off(m.chat.id)

    @bot.message_handler(commands=["on"])
    def cmd_on(m):
        if allowed(m.from_user.id): do_on(m.chat.id)

    @bot.message_handler(commands=["who"])
    def cmd_who(m):
        if allowed(m.from_user.id): show_sessions(m.chat.id)

    @bot.message_handler(commands=["status"])
    def cmd_status(m):
        if allowed(m.from_user.id): show_status(m.chat.id)

    _pending = {}

    @bot.callback_query_handler(func=lambda c: True)
    def on_button(call):
        if not allowed(call.from_user.id):
            bot.answer_callback_query(call.id, "Доступ только у владельца.", show_alert=True); return
        a, chat_id = call.data, call.message.chat.id
        if a == "status":
            st, _ = read_status()
            if "_error" not in st:
                bot.answer_callback_query(call.id,
                    f"Сейчас: {'включён' if st.get('enabled', True) else 'выключен'}")
            show_status(chat_id)
        elif a == "who":
            bot.answer_callback_query(call.id, "Запрашиваю…")
            show_sessions(chat_id)
        elif a == "off":
            bot.answer_callback_query(call.id, "Выключаю чит…", show_alert=True)
            do_off(chat_id)
        elif a == "on":
            bot.answer_callback_query(call.id, "Включаю чит…", show_alert=True)
            do_on(chat_id)
        elif a == "reason":
            _pending[chat_id] = "reason"
            bot.answer_callback_query(call.id, "Пришли текст причины")
            clean_send(chat_id, "✏️ Пришли текст причины одним сообщением:")
        elif a == "minver":
            _pending[chat_id] = "minver"
            bot.answer_callback_query(call.id, "Пришли номер версии")
            clean_send(chat_id, "🔢 Пришли номер минимальной версии (число):")

    @bot.message_handler(func=lambda m: m.chat.id in _pending)
    def on_pending(message):
        if not allowed(message.from_user.id): return
        what = _pending.pop(message.chat.id)
        try: bot.delete_message(message.chat.id, message.message_id)
        except Exception: pass
        st, sha = read_status()
        if "_error" in st:
            clean_send(message.chat.id, f"Ошибка чтения:\n{st['_error']}", main_kb()); return
        if what == "reason":
            st["reason"] = message.text.strip(); st["notice"] = message.text.strip()
            ok, err = write_status(st, sha)
            clean_send(message.chat.id,
                       f"✏️ Причина обновлена:\n{st['reason']}" if ok else f"Ошибка:\n{err}", main_kb())
        elif what == "minver":
            if not message.text.strip().isdigit():
                clean_send(message.chat.id, "Нужно число. Открой меню и попробуй снова.", main_kb()); return
            st["min_version"] = int(message.text.strip())
            ok, err = write_status(st, sha)
            clean_send(message.chat.id,
                       f"🔢 Мин. версия: {st['min_version']}" if ok else f"Ошибка:\n{err}", main_kb())


def setup_commands():
    if not bot: return
    try:
        bot.set_my_commands([
            types.BotCommand("menu",   "Открыть панель управления"),
            types.BotCommand("who",    "Кто сейчас играет"),
            types.BotCommand("status", "Текущий статус чита"),
            types.BotCommand("off",    "Выключить чит у всех"),
            types.BotCommand("on",     "Включить чит"),
        ])
    except Exception as e:
        print("set_my_commands:", e)


def run_bot():
    setup_commands()
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=30)
        except Exception as e:
            print("polling error:", e); time.sleep(5)


# ═════════════════════════════ запуск ════════════════════════════════

if __name__ == "__main__":
    print("CatMod: сервер сессий + бот в одном процессе.")
    if not GH_TOKEN:
        print("ВНИМАНИЕ: нет CATMOD_GH_TOKEN — выключатель не сможет писать статус.")

    if bot:
        # бот в отдельном потоке, сервер держит основной (Railway ждёт порт)
        threading.Thread(target=run_bot, daemon=True).start()
        print("Бот запущен в фоне.")
    else:
        print("CATMOD_BOT_TOKEN не задан — работает только сервер сессий.")

    run_server()
