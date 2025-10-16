import os
import sys
import json
import re
import subprocess
import threading
import asyncio
import aiohttp
from datetime import datetime, timedelta, timezone
from pathlib import Path
from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ------------------- Настройки -------------------
CRYPTO_PAY_TOKEN = "474508:AAVv9i7aPAhzNyIJNzeYhHJZYDUdothUbv3"
PAY_AMOUNT = 0.01
PAY_CURRENCY = "USDT"
ACCESS_HOURS = 24
BOT_TOKEN = "8217741357:AAEV__9RnBI_vPE5F1MigA2hyt1uG0ElCoE"
SCRIPT_PATH = "subitosend.py"
USER_DATA_DIR = Path("user_data")
USER_DATA_DIR.mkdir(exist_ok=True)
PAYMENTS_FILE = USER_DATA_DIR / "payments.json"
REF_FILE = USER_DATA_DIR / "referrals.json"

paid_users = {}
user_invoices = {}
ref_data = {}

def load_refs():
    if REF_FILE.exists():
        ref_data.update(json.loads(REF_FILE.read_text()))

def save_refs():
    REF_FILE.write_text(json.dumps(ref_data, indent=2))

def load_payments():
    if PAYMENTS_FILE.exists():
        try:
            data = json.loads(PAYMENTS_FILE.read_text())
            for uid, expiry_str in data.items():
                dt = datetime.fromisoformat(expiry_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                paid_users[int(uid)] = dt
        except Exception as e:
            print("Ошибка при загрузке платежей:", e)
def save_payments():
    try:
        serializable = {str(uid): expiry.isoformat() for uid, expiry in paid_users.items()}
        PAYMENTS_FILE.write_text(json.dumps(serializable, indent=2))
    except Exception as e:
        print("Ошибка при сохранении платежей:", e)

# ------------------- Валидация прокси -------------------
proxy_re = re.compile(r"^(?:(?P<user>[^:@]+):(?P<pass>[^:@]+)@)?(?P<host>[^:]+):(?P<port>\d{1,5})$")

def normalize_and_validate_proxy(text: str):
    if not text or not isinstance(text, str):
        return None
    t = text.strip()
    t = re.sub(r"^(socks5h?:\/\/)", "", t, flags=re.IGNORECASE)
    m = proxy_re.match(t)
    if not m:
        return None
    user = m.group("user")
    passwd = m.group("pass")
    host = m.group("host")
    port = m.group("port")
    if not (1 <= int(port) <= 65535):
        return None
    if user and passwd:
        return f"{user}:{passwd}@{host}:{port}"
    return f"{host}:{port}"

# ------------------- Оплата через CryptoBot -------------------
async def create_invoice(user_id):
    url = "https://pay.crypt.bot/api/createInvoice"
    headers = {"Crypto-Pay-API-Token": CRYPTO_PAY_TOKEN}
    data = {
        "asset": PAY_CURRENCY,
        "amount": PAY_AMOUNT,
        "description": "Оплата доступа к рассылке (24 часа)",
        "hidden_message": "Спасибо за оплату! Вы получите доступ на 24 часа.",
        "paid_btn_name": "viewItem",
        "paid_btn_url": "https://t.me/subitosenderbot",  # замените ссылку на своего бота
        "allow_comments": False,
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, data=data) as resp:
            res = await resp.json()
            if res.get("ok"):
                invoice = res["result"]
                user_invoices[user_id] = invoice["invoice_id"]
                return invoice["pay_url"]
            return None

async def check_payment_status(user_id):
    invoice_id = user_invoices.get(user_id)
    if not invoice_id:
        return False
    url = f"https://pay.crypt.bot/api/getInvoices?invoice_ids={invoice_id}"
    headers = {"Crypto-Pay-API-Token": CRYPTO_PAY_TOKEN}
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers) as resp:
            res = await resp.json()
            if res.get("ok") and res["result"]["items"]:
                status = res["result"]["items"][0]["status"]
                return status == "paid"
    return False

def has_active_subscription(user_id):
    expiry = paid_users.get(user_id)
    if not expiry:
        return False
    now = datetime.now(timezone.utc)
    if now > expiry:
        paid_users.pop(user_id, None)
        save_payments()
        return False
    return True
# ------------------- Пользовательские данные -------------------
paused_users = {}       # user_id -> True/False
stopped_users = {}      # user_id -> True/False
processes = {}          # user_id -> subprocess.Popen
user_settings = {}      # user_id -> {"pages": int, "message": str}

def get_user_folder(user_id):
    folder = USER_DATA_DIR / str(user_id)
    folder.mkdir(exist_ok=True)
    return folder

def save_proxy(user_id, proxy_text):
    folder = get_user_folder(user_id)
    with open(folder / "proxy.txt", "w", encoding="utf-8") as f:
        f.write(proxy_text)

def get_proxy(user_id):
    folder = get_user_folder(user_id)
    proxy_file = folder / "proxy.txt"
    if proxy_file.exists():
        return proxy_file.read_text().strip()
    return None

def save_cookies(user_id, path):
    folder = get_user_folder(user_id)
    dest = folder / "cookies.txt"
    os.replace(path, dest)
    return dest

def get_cookies_path(user_id):
    folder = get_user_folder(user_id)
    path = folder / "cookies.txt"
    if path.exists():
        return path
    return None

# ------------------- Кнопки -------------------
def add_main_menu_button(keyboard: InlineKeyboardMarkup):
    """Добавляет кнопку '🏠 Главное меню' внизу клавиатуры"""
    buttons = keyboard.inline_keyboard.copy()
    buttons.append([InlineKeyboardButton("🏠 Главное меню", callback_data="main_menu")])
    return InlineKeyboardMarkup(buttons)

def main_reply_keyboard():
    keyboard = [
        ["🏠 Главное меню"]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=False)

def main_menu_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🚀 Начать рассылку", callback_data="start_main")],
        [InlineKeyboardButton("💰 Реферальная система", callback_data="ref_system")],
        [InlineKeyboardButton("💌 Приветственное письмо", callback_data="set_greeting")],
        [InlineKeyboardButton("✏️ Задать текст скам пасты", callback_data="set_message")],
        [InlineKeyboardButton("📨 Моя паста", callback_data="show_message")],
        [InlineKeyboardButton("🍪 Загрузить cookies.txt", callback_data="upload_cookies")],
        [InlineKeyboardButton("🔧 Указать SOCKS5 прокси", callback_data="set_proxy")],
        [InlineKeyboardButton("📄 Мой прокси", callback_data="my_proxy")],
        [InlineKeyboardButton("🗑️ Удалить прокси", callback_data="clear_proxy")], 
        [InlineKeyboardButton("ℹ️ О боте", callback_data="about_bot")]
    ])

def pay_keyboard(pay_url):
    return InlineKeyboardMarkup([[InlineKeyboardButton("💳 Оплатить $5", url=pay_url)]])

def run_controls_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⏹ Стоп", callback_data="stop_script")]
    ])

def back_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Назад в меню", callback_data="back_main")]])

async def subscription_watcher(app):
    """Фоновая задача: проверяет истёкшие подписки каждые 5 минут."""
    while True:
        now = datetime.now(timezone.utc)
        expired = [uid for uid, expiry in paid_users.items() if now > expiry]
        for uid in expired:
            try:
                await app.bot.send_message(
                    chat_id=uid,
                    text="⏳ Ваша подписка истекла, продлите доступ, чтобы снова пользоваться ботом."
                )
            except Exception as e:
                print(f"Ошибка при уведомлении {uid}: {e}")
            paid_users.pop(uid, None)
        if expired:
            save_payments()
        await asyncio.sleep(1800)

# ------------------- Запуск subitosend.py -------------------
def run_subitosend(user_id, callback):
    paused_notified = False
    folder = get_user_folder(user_id)
    env = os.environ.copy()

    proxy = get_proxy(user_id)
    cookies = get_cookies_path(user_id)

    if proxy:
        env["PROXY"] = proxy
    if not proxy:
        asyncio.run(callback(user_id, "Прокси не указаны, отправка сообщений невозможна!", keyboard=back_keyboard()))
        return
    if cookies:
        env["COOKIES_FILE"] = str(cookies)
    if not cookies:
        asyncio.run(callback(user_id, "🍪 Аккаунт не загружен, отправьте cookies!", keyboard=back_keyboard()))
        return

    settings = user_settings.get(user_id, {})
    pages = settings.get("pages", 1)
    try:
        pages = int(pages)  # конвертируем в числ
    except (ValueError, TypeError):
        pages = 1
        env["NUM_PAGES"] = str(pages)
    message_text = settings.get("message")
    if not message_text:
        asyncio.run(callback(user_id, "✉️ Паста не указана, отправка сообщений невозможна!", keyboard=back_keyboard()))
        return
    greeting = settings.get("greeting", "")
    if not greeting:
        asyncio.run(callback(user_id, "✉️ Приветственное письмо не указано, отправка не возможна!", keyboard=back_keyboard()))
        return
    env["MESSAGE_TEXT"] = str(message_text)
    env["GREETING_TEXT"] = str(greeting)
    delay = settings.get("delay", 0)
    env["MESSAGE_DELAY"] = str(delay)

    try:
        process = subprocess.Popen(
            [sys.executable, SCRIPT_PATH],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env
        )
        processes[user_id] = process
        paused_users[user_id] = False
        stopped_users[user_id] = False

        # уведомление о кнопках управления
        asyncio.run(callback(user_id, "🚀 Парс обьявлений начат, в ближайшее время начнется рассылка.", keyboard=run_controls_keyboard()))
        for line in process.stdout:

            line = line.strip()
            if not line:
                continue

            print(f"[{user_id}] {line}")
            
            if stopped_users[user_id]:
                process.wait()
                asyncio.run(callback(user_id, "🎉 Рассылка завершена."))
                processes.pop(user_id, None)
                paused_users.pop(user_id, None)
                stopped_users.pop(user_id, None)
                

            if "Пасты отправлены:" in line:
                asyncio.run(callback(user_id, f"✅ {line}", keyboard=run_controls_keyboard()))
            elif "Аккаунт заблокирован" in line:
                process.wait()
                asyncio.run(callback(user_id, f"{line}"))
                processes.pop(user_id, None)
                paused_users.pop(user_id, None)
                stopped_users.pop(user_id, None)
            elif "Пасты не были отправлены:" in line:
                asyncio.run(callback(user_id, f"❌ {line}", keyboard=run_controls_keyboard()))

        process.wait()
        asyncio.run(callback(user_id, "🎉 Рассылка завершена."))
        processes.pop(user_id, None)
        paused_users.pop(user_id, None)
        stopped_users.pop(user_id, None)

    except Exception as e:
        asyncio.run(callback(user_id, f"⚠️ Ошибка при запуске: {e}"))
    

# ------------------- Telegram handlers -------------------
async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message:
        user = update.message.from_user
    elif update.callback_query:
        user = update.callback_query.from_user
    args = context.args
    if args and args[0].startswith("ref_"):
        inviter_id = int(args[0].split("_")[1])
        if inviter_id != user.id:
            ref_data.setdefault(str(user.id), {"invited_by": inviter_id, "paid_count": 0})
            save_refs()
    else:
        ref_data.setdefault(str(user.id), {"invited_by": None, "paid_count": 0})
        save_refs()
    if update.message:
        await update.message.reply_text("🏠 Главное меню", reply_markup=main_menu_keyboard())
    elif update.callback_query:
        await update.callback_query.edit_message_text("Главное меню:", reply_markup=main_menu_keyboard())

async def send_callback_message(user_id, text, keyboard=None):
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    async with app:
        await app.bot.send_message(chat_id=user_id, text=text, reply_markup=keyboard)

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id

    if query.data == "ref_system":
        username = (await context.bot.get_me()).username
        link = f"https://t.me/{username}?start=ref_{user_id}"
        invited = [u for u in ref_data.values() if u.get("invited_by") == int(user_id)]
        invited_count = len(invited)
        paid_count = ref_data.get(str(user_id), {}).get("paid_count", 0)
        text = (
            "💰 *Реферальная система*\n\n"
            f"Ваша ссылка:\n`{link}`\n\n"
            f"👥 Приглашено пользователей: {invited_count}\n"
            f"✅ Оплаченных счетов по вашей ссылке: {paid_count}\n\n"
            "1 оплаченный счет = 1.5$ Вам на вывод\n"
            "За выплатой обратитесь к @XAYHNXYAY"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=back_keyboard())
        return

    if query.data == "start_main":
        if not has_active_subscription(user_id):
            pay_url = await create_invoice(user_id)
            if not pay_url:
                await query.edit_message_text("❌ Ошибка при создании счёта. Попробуйте позже.")
                return
            await query.edit_message_text(
                f"💰 Для доступа необходимо оплатить **${PAY_AMOUNT} {PAY_CURRENCY}**.\n\n"
                "После оплаты нажмите кнопку ниже, чтобы проверить статус платежа.",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("💳 Перейти к оплате", url=pay_url)],
                    [InlineKeyboardButton("🔄 Проверить оплату", callback_data="check_payment")],
                    [InlineKeyboardButton("🔙 Назад в меню", callback_data="back_main")]])
            )
            return

        await query.edit_message_text("Введите количество объявлений для рассылки (например, 30):", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Назад в меню", callback_data="back_main")]])
            )
        context.user_data["awaiting_pages"] = True
        return
    
    if query.data == "check_payment":
        paid = await check_payment_status(user_id)
        inviter = ref_data.get(str(user_id), {}).get("invited_by")
        if paid:
            expiry_time = datetime.now(timezone.utc) + timedelta(hours=ACCESS_HOURS)
            paid_users[int(user_id)] = expiry_time
            save_payments()
            if inviter:
                inviter = str(inviter)
                ref_data[inviter]["paid_count"] = ref_data.get(inviter, {}).get("paid_count", 0) + 1
                save_refs()
            await query.edit_message_text(
                f"✅ Оплата получена!\nТеперь вы можете пользоваться ботом 24 часа.\n\n"
                f"🕒 Подписка активна до: `{expiry_time.strftime('%Y-%m-%d %H:%M:%S')} UTC`",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🚀 Начать рассылку", callback_data="start_main")],
                    [InlineKeyboardButton("🔙 Назад в меню", callback_data="back_main")]
                ])
            )
        else:
            await query.edit_message_text(
                "❌ Оплата не найдена. Подождите немного и попробуйте снова.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Проверить оплату снова", callback_data="check_payment")],
                    [InlineKeyboardButton("🔙 Назад в меню", callback_data="back_main")]])
            )
        return

    if query.data == "toggle_pause":
        paused_users[user_id] = not paused_users.get(user_id, False)
        msg = "⏸ Рассылка приостановлена." if paused_users[user_id] else "▶ Рассылка возобновлена."
        await query.edit_message_text(msg, reply_markup=run_controls_keyboard())
        return

    if query.data == "stop_script":
        stopped_users[user_id] = True
        process = processes.get(user_id)
        if process and process.poll() is None:
            try:
                process.terminate() 
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()  # если завис — убиваем насильно
                await query.edit_message_text("⏹ Рассылка полностью остановлена.", reply_markup=main_menu_keyboard())
            except Exception as e:
                await query.edit_message_text(f"⚠️ Ошибка при остановке процесса: {e}", reply_markup=main_menu_keyboard())
            finally:
                processes.pop(user_id, None)
                paused_users.pop(user_id, None)
                stopped_users.pop(user_id, None)
        else:
            await query.edit_message_text("⏹ Рассылка уже остановлена.", reply_markup=main_menu_keyboard())
            return
    
    if query.data == "set_message":
        await query.edit_message_text("✏️ Пришлите текст сообщения, которое будет отправляться продавцам.", parse_mode="Markdown", reply_markup=back_keyboard())
        context.user_data["awaiting_message"] = True
        return
    
    if query.data == "set_greeting":
        msggg = user_settings.get(user_id, {}).get("greeting", "")
        text = (
            f"📨 Ваш текущий приветственный текст:\n\n{msggg}\n"
            "Отправьте новое сообщение если хотите изменить приветственный текст"
            )
        if msggg:
            await query.edit_message_text(text, reply_markup=back_keyboard())
        else:
            await query.edit_message_text(
                "💌 Пришлите текст приветственного письма, которое будет отправляться перед основными сообщениями.",reply_markup=back_keyboard())
        context.user_data["awaiting_greeting"] = True
        return
    
    if query.data == "show_message":
        message = user_settings.get(user_id, {}).get("message", "")
        if message:
            await query.edit_message_text(f"📨 Ваш текущий текст сообщения:\n\n{message}", reply_markup=back_keyboard())
        else:
            await query.edit_message_text("⚠️ Вы еще не задали текст сообщения.", reply_markup=back_keyboard())
        return

    if query.data == "upload_cookies":
        cookies_file = get_cookies_path(user_id)
        if cookies_file:
            await query.edit_message_text(
                f"🍪 Cookies уже загружены.\n\n"
                "Если вы хотите их сменить — просто отправьте новый `.txt` файл.",
                reply_markup=back_keyboard(),
                parse_mode="Markdown"
            )
        else:
            await query.edit_message_text("📤 Отправьте файл cookies в формате `.txt`.",reply_markup=back_keyboard())
        context.user_data["awaiting_cookies"] = True
        return

    if query.data == "set_proxy":
        await query.edit_message_text("Отправь прокси в формате `host:port` или `user:pass@host:port`", parse_mode="Markdown", reply_markup=back_keyboard())
        context.user_data["awaiting_proxy"] = True
        return

    if query.data == "my_proxy":
        proxy = get_proxy(user_id)
        text = f"Твой текущий прокси: `{proxy}`" if proxy else "У тебя не указан прокси."
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=back_keyboard())
        return
    
    if query.data == "clear_proxy":
        folder = get_user_folder(user_id)
        proxy_file = folder / "proxy.txt"
        if proxy_file.exists():
            proxy_file.unlink()
            await query.edit_message_text("✅ Твой прокси удалён.", reply_markup=back_keyboard())
        else:
            await query.edit_message_text("У тебя не было сохранённого прокси.", reply_markup=back_keyboard())
        return
    
    if query.data == "about_bot":
        text = (
            "ℹ️ *О боте:*\n\n"
            "- Данный бот представляет функцию автопарса и сендера на заданное количество объявлений.\n"
            "- Парсятся свежие объявления со специальными фильтрами, которые направляют на самых живых и настоящих продавцов.\n"
            "- Отправка осуществляется двумя сообщениями, приветственное и затем скам-паста.\n"
            "- Перед отправкой вы задаете задержку с которой система будет отписывать продавцам. Указывать в секундах.\n"
            "- Также ознакомьтесь с реферальной системой."
            )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=back_keyboard())


    if query.data == "back_main":
        await show_main_menu(update, context)
        return

async def file_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    if context.user_data.get("awaiting_cookies"):
        document = update.message.document
        if not document or not document.file_name.endswith(".txt"):
            await update.message.reply_text("❌ Отправьте файл с расширением .txt")
            return
        file = await document.get_file()
        path = USER_DATA_DIR / f"{user_id}_temp_cookies.txt"
        await file.download_to_drive(str(path))
        save_cookies(user_id, path)
        context.user_data.pop("awaiting_cookies", None)
        await update.message.reply_text(
            f"✅ Cookies были успешно загружены из файла `{document.file_name}`.",
            parse_mode="Markdown",
            reply_markup=back_keyboard()
        )
        await show_main_menu(update, context)
        return

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    text = update.message.text.strip() if update.message.text else ""

    if text == "🏠 Главное меню":
        await show_main_menu(update, context)
        return
    


    # ----- Ввод прокси -----
    if context.user_data.get("awaiting_proxy"):
        normalized = normalize_and_validate_proxy(text)
        context.user_data.pop("awaiting_proxy", None)
        if not normalized:
            await update.message.reply_text("❌ Неверный формат прокси. Используй host:port или user:pass@host:port.")
            await show_main_menu(update, context)
            return
        save_proxy(user_id, normalized)
        await update.message.reply_text(f"✅ Прокси сохранён: {normalized}")
        await show_main_menu(update, context)
        return

    # ----- Ввод текста сообщения -----
    if context.user_data.get("awaiting_message"):
        context.user_data.pop("awaiting_message", None)
        if user_id not in user_settings:
            user_settings[user_id] = {}
        user_settings[user_id]["message"] = text
        await update.message.reply_text(f"✅ Текст сообщения сохранён:\n\n{text}")
        await show_main_menu(update, context)
        return
    
    if context.user_data.get("awaiting_greeting"):
        context.user_data.pop("awaiting_greeting", None)
        if user_id not in user_settings:
            user_settings[user_id] = {}
        user_settings[user_id]["greeting"] = text
        await update.message.reply_text(f"💌 Приветственное письмо сохранено:\n\n{text}")
        await show_main_menu(update, context)
        return

    # ----- Ввод количества страниц -----
    if context.user_data.get("awaiting_pages"):
        context.user_data.pop("awaiting_pages", None)
        if not has_active_subscription(user_id):
            await update.message.reply_text("⚠️ Ваша подписка истекла. Оплатите доступ снова через меню.")
            return
        try:
            pages = int(text)
        except ValueError:
            await update.message.reply_text("❌ Нужно ввести число")
            await show_main_menu(update, context)
            return
        if user_id not in user_settings:
            user_settings[user_id] = {}
        user_settings[user_id]["pages"] = pages
        await update.message.reply_text(
            f"✅ Количество объявлений сохранено: {pages}\n\n"
            "⏱ Теперь введите задержку между сообщениями (в секундах, например 600):"
            )
        context.user_data["awaiting_delay"] = True
        return
    if context.user_data.get("awaiting_delay"):
        context.user_data.pop("awaiting_delay", None)
        try:
            delay = float(text)
            if delay < 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Введите положительное число (например 3 или 5.5).")
            await show_main_menu(update, context)
            return
        if user_id not in user_settings:
            user_settings[user_id] = {}
        user_settings[user_id]["delay"] = delay

        await update.message.reply_text(f"✅ Задержка между сообщениями сохранена: {delay} сек.\n\n🚀 Запускаю рассылку...")
        threading.Thread(target=run_subitosend, args=(user_id, send_callback_message), daemon=True).start()
        return

    await show_main_menu(update, context)

# ------------------- MAIN -------------------
def main():
    load_refs()
    load_payments()
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", show_main_menu))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.Document.ALL, file_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    print("Бот запущен.")
    app.run_polling()
    
    loop = asyncio.get_event_loop()
    loop.create_task(subscription_watcher(app))

if __name__ == "__main__":
    main()