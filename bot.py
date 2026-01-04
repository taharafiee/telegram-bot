import time
import re
import os
import json

import gspread
from google.oauth2.service_account import Credentials

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ================== ENV ==================
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
if not SPREADSHEET_ID:
    raise RuntimeError("SPREADSHEET_ID is not set")

WORKSHEET_NAME = os.getenv("WORKSHEET_NAME", "Sheet1")

TRACKING_CHANNEL = os.getenv("TRACKING_CHANNEL", "")
SUPPORT_PHONE = os.getenv("SUPPORT_PHONE", "—")

CACHE_TTL_SECONDS = 20

COL_NAME = "نام"
COL_PHONE = "شماره تماس"
COL_STATUS = "وضعیت ارسال"
COL_SENT_DATE = "تاریخ ارسال"

# ================ UTILS =================
def fa_to_en_digits(s: str) -> str:
    return s.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))

def normalize_text(s: str) -> str:
    return (s or "").strip()

def normalize_name(s: str) -> str:
    return normalize_text(s).replace("‌", " ").lower()

def normalize_phone(s: str) -> str:
    s = fa_to_en_digits(s)
    s = re.sub(r"\D+", "", s)
    if s.startswith("98"):
        s = s[2:]
    if s.startswith("0"):
        s = s[1:]
    return s

def normalize_status(s: str) -> str:
    s = normalize_text(s).replace("‌", " ")
    if s.replace(" ", "") == "درحالارسال":
        return "در حال ارسال"
    return s

def build_message(name: str, status: str, sent_date: str) -> str:
    status = normalize_status(status)

    status_messages = {
        "ارسال شده": f"🟢 وضعیت سفارش: ارسال شده\n\n{name} عزیز 👋\nسفارش شما در تاریخ {sent_date} ارسال شده است.\n\n🔗 کانال رهگیری:\n{TRACKING_CHANNEL}",
        "در حال ارسال": f"🟡 وضعیت سفارش: در حال ارسال\n\n{name} عزیز 👋\nسفارش شما در حال آماده‌سازی است.\n\n🔗 کانال رهگیری:\n{TRACKING_CHANNEL}",
    }

    return status_messages.get(
        status,
        f"🔴 وضعیت سفارش: ارسال نشده\n\n{name} عزیز 👋\nسفارش شما حداکثر تا ۵ روز آینده ارسال خواهد شد.\n\n📞 پشتیبانی:\n{SUPPORT_PHONE}"
    )

# ============== GOOGLE SHEETS ==============
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
]

creds_json = os.getenv("GOOGLE_CREDS_JSON")
if not creds_json:
    raise RuntimeError("GOOGLE_CREDS_JSON is not set")

creds = Credentials.from_service_account_info(
    json.loads(creds_json),
    scopes=SCOPES
)
gc = gspread.authorize(creds)

_cache = {"ts": 0, "headers": [], "rows": []}

def get_cached_data():
    now = time.time()
    if not _cache["rows"] or now - _cache["ts"] > CACHE_TTL_SECONDS:
        try:
            ws = gc.open_by_key(SPREADSHEET_ID).worksheet(WORKSHEET_NAME)
            values = ws.get_all_values()
            if not values:
                return [], []

            _cache["headers"] = values[0]
            _cache["rows"] = values[1:]
            _cache["ts"] = now
        except Exception as e:
            print(f"[ERROR] Google Sheets: {e}")
            return [], []

    return _cache["headers"], _cache["rows"]

def find_col_index(headers, col_name: str) -> int:
    for i, h in enumerate(headers):
        if normalize_text(h) == col_name:
            return i
    return -1

# ================ HANDLERS =================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[
        InlineKeyboardButton("🔍 جستجو با نام", callback_data="by_name"),
        InlineKeyboardButton("📞 جستجو با شماره", callback_data="by_phone"),
    ]]
    await update.message.reply_text(
        "سلام 👋\nروش پیگیری سفارش رو انتخاب کن:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    context.user_data.clear()

    if q.data == "by_name":
        context.user_data["mode"] = "name"
        await q.message.reply_text("✍️ نام خود را وارد کنید:")

    elif q.data == "by_phone":
        context.user_data["mode"] = "phone"
        await q.message.reply_text("✍️ شماره تماس خود را وارد کنید:")

async def handle_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    mode = context.user_data.get("mode")
    if not mode:
        await update.message.reply_text("❗ ابتدا /start رو بزن.")
        return

    raw_input = update.message.text
    user_input = normalize_name(raw_input)
    user_phone = normalize_phone(raw_input)

    headers, rows = get_cached_data()

    idx_name = find_col_index(headers, COL_NAME)
    idx_phone = find_col_index(headers, COL_PHONE)
    idx_status = find_col_index(headers, COL_STATUS)
    idx_sent = find_col_index(headers, COL_SENT_DATE)

    if -1 in (idx_name, idx_phone, idx_status, idx_sent):
        await update.message.reply_text("⚠️ ساختار فایل اکسل مشکل دارد.")
        return

    for r in rows:
        name = normalize_name(r[idx_name]) if idx_name < len(r) else ""
        phone = normalize_phone(r[idx_phone]) if idx_phone < len(r) else ""
        status = normalize_text(r[idx_status]) if idx_status < len(r) else ""
        sent_date = normalize_text(r[idx_sent]) if idx_sent < len(r) else ""

        if (mode == "name" and user_input == name) or \
           (mode == "phone" and user_phone == phone):

            await update.message.reply_text(
                build_message(name or "دوست عزیز", status, sent_date)
            )
            context.user_data.clear()
            return

    await update.message.reply_text("❌ سفارشی پیدا نشد.")
    context.user_data.clear()

# ============== MAIN =================
def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_query))

    print("[SYSTEM] Bot is online.")
    app.run_polling()

if __name__ == "__main__":
    main()
