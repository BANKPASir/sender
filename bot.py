import os
import sqlite3
import threading
import time
from datetime import datetime

from flask import Flask
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

BOT_TOKEN = os.getenv("BOT_TOKEN", "9131791447:AAEHTQN5hsnpy52GM8m_-UBs1JTKXaxbmOk")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8807046248") or 0)
DB = "bot.db"

# ---------- Database ----------
def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
            joined_at TEXT, referrer_id INTEGER)""")
        c.execute("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)")

def get_setting(k, default=""):
    with db() as c:
        row = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return row["v"] if row else default

def set_setting(k, v):
    with db() as c:
        c.execute("INSERT INTO settings(k,v) VALUES(?,?) "
                  "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

def is_admin(uid):
    return bool(ADMIN_ID and uid == ADMIN_ID)

def group_link():
    return get_setting("group_link", os.getenv("GROUP_LINK", ""))

# ---------- UI ----------
def main_keyboard(uid, username):
    btns = []
    link = group_link()
    if link:
        btns.append([InlineKeyboardButton("📥 عضویت در گروه", url=link)])
    share = f"https://t.me/share/url?url=https://t.me/{username}?start=ref_{uid}&text=عضو گروه شو! 🎉"
    btns.append([InlineKeyboardButton("🔗 دعوت دوستان (لینک معرف)", url=share)])
    btns.append([InlineKeyboardButton("🏆 رتبه‌بندی معرف‌ها", callback_data="top")])
    if is_admin(uid):
        btns.append([InlineKeyboardButton("⚙️ تنظیم لینک گروه", callback_data="ask_link")])
        btns.append([InlineKeyboardButton("📊 آمار", callback_data="stats"),
                     InlineKeyboardButton("📢 ارسال همگانی", callback_data="help_broadcast")])
    return InlineKeyboardMarkup(btns)

# ---------- Handlers ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    referrer_id = None
    if context.args and context.args[0].startswith("ref_"):
        try:
            referrer_id = int(context.args[0][4:])
            if referrer_id == user.id:
                referrer_id = None
        except ValueError:
            referrer_id = None
    with db() as c:
        exists = c.execute("SELECT 1 FROM users WHERE user_id=?", (user.id,)).fetchone()
        if not exists:
            c.execute("INSERT INTO users VALUES(?,?,?,?,?)",
                      (user.id, user.username or "", user.first_name or "",
                       datetime.now().isoformat(), referrer_id))
    await update.message.reply_text(
        "👋 سلام! به ربات عضو‌گیر خوش اومدی.\n\n"
        "👇 اول عضو گروه شو، بعد با لینک معرفت دوستاتو بیار و تو رتبه‌بندی بالا برو!",
        reply_markup=main_keyboard(user.id, context.bot.username))

async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.data == "top":
        with db() as c:
            rows = c.execute(
                """SELECT u.first_name, u.username, COUNT(r.user_id) n
                   FROM users u JOIN users r ON r.referrer_id = u.user_id
                   GROUP BY u.user_id ORDER BY n DESC LIMIT 10""").fetchall()
        text = "🏆 رتبه‌بندی بهترین معرف‌ها:\n\n" + (
            "\n".join(f"{i+1}. {r['first_name'] or r['username'] or r['user_id']} — {r['n']} نفر"
                      for i, r in enumerate(rows)) or "هنوز کسی دعوت نکرده!")
        await q.edit_message_text(text)
    elif q.data == "stats" and is_admin(q.from_user.id):
        with db() as c:
            total = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            refs = c.execute("SELECT COUNT(*) n FROM users WHERE referrer_id IS NOT NULL").fetchone()["n"]
        await q.edit_message_text(f"📊 آمار ربات\n\n👥 کل کاربران: {total}\n🔗 عضو شده با معرف: {refs}")
    elif q.data == "help_broadcast":
        await q.edit_message_text("📢 برای ارسال همگانی بنویس:\n`/broadcast متن پیام`", parse_mode="Markdown")
    elif q.data == "ask_link" and is_admin(q.from_user.id):
        context.user_data["awaiting_link"] = True
        await q.edit_message_text("🔗 لینک گروه رو همینجا بفرست (مثلاً `https://t.me/yourgroup`):", parse_mode="Markdown")

async def receive_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("awaiting_link") and is_admin(update.effective_user.id):
        link = update.message.text.strip()
        if link.startswith(("http://", "https://")):
            set_setting("group_link", link)
            context.user_data["awaiting_link"] = False
            await update.message.reply_text(f"✅ لینک گروه تنظیم شد: {link}")
        else:
            await update.message.reply_text("❌ لینک معتبر نیست — باید با `http://` یا `https://` شروع بشه. دوباره بفرست.")

async def setlink(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("مثال: `/setlink https://t.me/yourgroup`", parse_mode="Markdown")
        return
    set_setting("group_link", context.args[0])
    await update.message.reply_text(f"✅ لینک گروه تنظیم شد: {context.args[0]}")

async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id) or not context.args:
        return
    text = " ".join(context.args)
    with db() as c:
        ids = [r["user_id"] for r in c.execute("SELECT user_id FROM users").fetchall()]
    ok = fail = 0
    for uid in ids:
        try:
            await context.bot.send_message(uid, text)
            ok += 1
        except Exception:
            fail += 1
    await update.message.reply_text(f"📢 ارسال تمام شد ✅ {ok} موفق / ❌ {fail} ناموفق")

# ---------- Keep-alive (Render free) ----------
app = Flask(__name__)
@app.route("/")
def health():
    return "OK", 200

def run_health():
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")), use_reloader=False)

def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN env var is missing!")
    init_db()
    print("DB ready, starting health server...", flush=True)
    threading.Thread(target=run_health, daemon=True).start()
    time.sleep(1)
    print("Starting bot polling...", flush=True)
    application = Application.builder().token(BOT_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("setlink", setlink))
    application.add_handler(CommandHandler("broadcast", broadcast))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, receive_link))
    application.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()