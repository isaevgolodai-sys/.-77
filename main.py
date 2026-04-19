#!/usr/bin/env python3
"""
MEDIA BOT v6.0 - ПОЛНАЯ ВЕРСИЯ
- Проверка подписки (отдельно на каждое зеркало)
- Управление зеркалами в админке
- Сообщения в поддержку (на всех ботов)
"""

import os
import asyncio
import sqlite3
import random
import string
import subprocess
import sys
from datetime import datetime, date, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery, FSInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder

# ==================== КОНФИГ ====================
MAIN_BOT_TOKEN = "8297157886:AAExE1i7RJ7CkdCkNNg4Or0cN4zYsUjZ9m0"
ADMIN_PASSWORD = "4230aA"
ADMIN_IDS = [5981327989, 8600715607]  # ТВОИ АДМИНЫ (сюда приходят сообщения)

# Канал для подписки (можно менять в админке каждого зеркала)
DEFAULT_CHANNEL = "vipka_solomki"

DB_PATH = "media_bot.db"

os.makedirs("mirrors", exist_ok=True)
os.makedirs("media", exist_ok=True)

# ==================== БД ====================
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
c = conn.cursor()

# Пользователи
c.execute('''CREATE TABLE IF NOT EXISTS users 
             (tg_id INTEGER PRIMARY KEY, username TEXT, diamonds INTEGER DEFAULT 0, 
              vip_expiry TEXT, last_bonus DATE, daily_vip_watch INTEGER DEFAULT 0,
              mirrors_created INTEGER DEFAULT 0, last_mirror_date DATE)''')

# Контент
c.execute('''CREATE TABLE IF NOT EXISTS videos 
             (id INTEGER PRIMARY KEY, file_id TEXT, type TEXT, views INTEGER DEFAULT 0)''')
c.execute('''CREATE TABLE IF NOT EXISTS photos 
             (id INTEGER PRIMARY KEY, file_id TEXT, views INTEGER DEFAULT 0)''')

# Зеркала (созданные пользователями)
c.execute('''CREATE TABLE IF NOT EXISTS mirrors 
             (id INTEGER PRIMARY KEY AUTOINCREMENT, bot_token TEXT, owner_id INTEGER, 
              created_at TEXT, is_active INTEGER DEFAULT 1, port INTEGER,
              channel_to_check TEXT, check_subscription INTEGER DEFAULT 0)''')

# Транзакции
c.execute('''CREATE TABLE IF NOT EXISTS transactions 
             (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount INTEGER, 
              diamonds INTEGER, status TEXT, created_at TEXT)''')

# Промокоды
c.execute('''CREATE TABLE IF NOT EXISTS promocodes 
             (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, diamonds INTEGER, 
              uses_left INTEGER, created_by INTEGER, created_at TEXT)''')
c.execute('''CREATE TABLE IF NOT EXISTS used_promocodes 
             (user_id INTEGER, code TEXT, used_at TEXT)''')

# Настройки (для каждого зеркала свои, хранятся в таблице mirrors)
c.execute('''CREATE TABLE IF NOT EXISTS global_settings 
             (key TEXT PRIMARY KEY, value TEXT)''')

# Админ логи
c.execute('''CREATE TABLE IF NOT EXISTS admin_logs 
             (id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER, action TEXT, time TEXT)''')

# Задания TikTok
c.execute('''CREATE TABLE IF NOT EXISTS tiktok_tasks 
             (user_id INTEGER PRIMARY KEY, screenshots INTEGER DEFAULT 0, 
              liked INTEGER DEFAULT 0, completed INTEGER DEFAULT 0)''')

# Рассылка
c.execute('''CREATE TABLE IF NOT EXISTS broadcast_queue 
             (id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT, 
              sent_to INTEGER DEFAULT 0, status TEXT, created_at TEXT)''')

# Сообщения в поддержку
c.execute('''CREATE TABLE IF NOT EXISTS support_messages 
             (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, username TEXT, 
              message TEXT, created_at TEXT, is_read INTEGER DEFAULT 0)''')

# Настройки по умолчанию
default_settings = [
    ("vip_price", "100"),
    ("vip_days", "30"),
    ("diamonds_10", "50"),
    ("diamonds_20", "90"),
    ("diamonds_30", "130"),
    ("diamonds_40", "170"),
    ("diamonds_50", "210"),
    ("diamonds_100", "400"),
    ("mirror_price", "5"),
    ("mirror_max_daily", "34"),
    ("requisites", "Сбер: 1234 5678 9012 3456\nТинькофф: 9876 5432 1098 7654"),
]

for key, val in default_settings:
    c.execute("INSERT OR IGNORE INTO global_settings (key, value) VALUES (?, ?)", (key, val))

conn.commit()

# ==================== СОСТОЯНИЯ ====================
class AdminStates(StatesGroup):
    waiting_password = State()
    waiting_diamond_price = State()
    waiting_requisites = State()
    waiting_mirror_price = State()
    waiting_vip_price = State()
    waiting_video_upload = State()
    waiting_photo_upload = State()
    waiting_promocode = State()
    waiting_broadcast = State()
    waiting_new_mirror_token = State()
    waiting_support_reply = State()
    waiting_channel = State()

class UserStates(StatesGroup):
    waiting_promocode = State()
    waiting_mirror_token = State()
    waiting_tiktok_screenshot = State()
    waiting_support_message = State()

# ==================== БОТ ====================
bot = Bot(token=MAIN_BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# ==================== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ====================
def get_user(tg_id):
    c.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
    user = c.fetchone()
    if not user:
        c.execute("INSERT INTO users (tg_id, diamonds, last_bonus) VALUES (?, 0, ?)", 
                  (tg_id, date.today().isoformat()))
        conn.commit()
        return get_user(tg_id)
    return user

def is_vip(tg_id):
    user = get_user(tg_id)
    if user[3]:
        return datetime.fromisoformat(user[3]) > datetime.now()
    return False

def get_mirror_settings():
    """Получает настройки текущего бота (из таблицы mirrors)"""
    c.execute("SELECT channel_to_check, check_subscription FROM mirrors WHERE bot_token = ?", (MAIN_BOT_TOKEN,))
    mirror = c.fetchone()
    if mirror:
        return mirror[0], mirror[1]
    return DEFAULT_CHANNEL, 0

async def check_subscription(user_id: int) -> bool:
    """Проверяет подписку на канал (настройки текущего бота)"""
    channel, enabled = get_mirror_settings()
    
    if enabled != 1:
        return True  # Проверка выключена
    
    try:
        member = await bot.get_chat_member(f"@{channel}", user_id)
        return member.status in ['member', 'administrator', 'creator']
    except:
        return False

# ==================== MIDDLEWARE ПРОВЕРКИ ПОДПИСКИ ====================
@dp.message()
async def subscription_middleware(message: Message):
    if message.text and message.text.startswith('/'):
        return  # Команды пропускаем
    
    if not await check_subscription(message.from_user.id):
        channel, _ = get_mirror_settings()
        await message.answer(
            f"❌ **ДОСТУП ЗАКРЫТ!**\n\n"
            f"Чтобы пользоваться ботом, подпишись на канал:\n"
            f"👉 [КАНАЛ](https://t.me/{channel})\n\n"
            f"После подписки нажми /start",
            parse_mode="Markdown",
            disable_web_page_preview=True
        )
        return

@dp.callback_query()
async def callback_subscription_middleware(call: CallbackQuery):
    if not await check_subscription(call.from_user.id):
        channel, _ = get_mirror_settings()
        await call.message.answer(
            f"❌ Подпишись на канал: [КАНАЛ](https://t.me/{channel})",
            parse_mode="Markdown"
        )
        await call.answer()
        return

# ==================== КНОПКИ ====================
def main_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🎬 ВИДЕО", callback_data="watch_video")
    kb.button(text="📸 ФОТО", callback_data="watch_photo")
    kb.button(text="👑 VIP", callback_data="vip_content")
    kb.button(text="💎 МАГАЗИН", callback_data="shop")
    kb.button(text="🎁 ПРОМОКОД", callback_data="enter_promocode")
    kb.button(text="📱 ЗАДАНИЕ TikTok", callback_data="task_tiktok")
    kb.button(text="🎁 БОНУС", callback_data="daily_bonus")
    kb.button(text="🪞 СОЗДАТЬ ЗЕРКАЛО", callback_data="create_mirror")
    kb.button(text="👤 ПРОФИЛЬ", callback_data="profile")
    kb.button(text="📩 ПОДДЕРЖКА", callback_data="support")
    kb.adjust(2)
    return kb.as_markup()

def admin_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 СТАТИСТИКА", callback_data="admin_stats")
    kb.button(text="🎬 ДОБАВИТЬ ВИДЕО", callback_data="admin_add_video")
    kb.button(text="📸 ДОБАВИТЬ ФОТО", callback_data="admin_add_photo")
    kb.button(text="🪞 УПРАВЛЕНИЕ ЗЕРКАЛАМИ", callback_data="admin_mirrors")
    kb.button(text="💰 ЦЕНЫ", callback_data="admin_prices")
    kb.button(text="💳 РЕКВИЗИТЫ", callback_data="admin_requisites")
    kb.button(text="👑 VIP ЦЕНА", callback_data="admin_vip_price")
    kb.button(text="🎟 ПРОМОКОДЫ", callback_data="admin_promocodes")
    kb.button(text="📢 РАССЫЛКА", callback_data="admin_broadcast")
    kb.button(text="🔘 ПРОВЕРКА ПОДПИСКИ", callback_data="admin_toggle_subscription")
    kb.button(text="📩 СООБЩЕНИЯ В ПОДДЕРЖКУ", callback_data="admin_support_messages")
    kb.button(text="🔙 ВЫХОД", callback_data="admin_exit")
    kb.adjust(2)
    return kb.as_markup()

# ==================== СТАРТ ====================
@dp.message(Command("start"))
async def start(message: Message):
    if not await check_subscription(message.from_user.id):
        channel, _ = get_mirror_settings()
        await message.answer(
            f"❌ **ДОСТУП ЗАКРЫТ!**\n\n"
            f"Подпишись на канал:\n"
            f"👉 [КАНАЛ](https://t.me/{channel})",
            parse_mode="Markdown"
        )
        return
    
    get_user(message.from_user.id)
    await message.answer(
        "🔥 **MEDIA BOT v6.0** 🔥\n\n"
        "📹 Смотри видео и фото\n"
        "👑 VIP контент - 5 роликов/день + 5💎\n"
        "💎 Алмазы для VIP и зеркал\n"
        "🎟 Промокоды - получай бонусы\n"
        "🪞 Создай свое зеркало за 5💎\n"
        "📱 Задания TikTok - получай алмазы\n\n"
        f"💎 Твои алмазы: {get_user(message.from_user.id)[2]}",
        parse_mode="Markdown",
        reply_markup=main_keyboard()
    )

@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(call: CallbackQuery):
    await call.message.edit_text(
        "🔥 **ГЛАВНОЕ МЕНЮ**",
        reply_markup=main_keyboard()
    )
    await call.answer()

@dp.callback_query(F.data == "profile")
async def profile(call: CallbackQuery):
    user = get_user(call.from_user.id)
    vip_status = "✅ АКТИВЕН" if is_vip(call.from_user.id) else "❌ НЕ АКТИВЕН"
    if is_vip(call.from_user.id):
        expiry = datetime.fromisoformat(user[3]).strftime('%d.%m.%Y')
        vip_status += f" (до {expiry})"
    
    await call.message.edit_text(
        f"👤 **ПРОФИЛЬ**\n\n"
        f"🆔 ID: {user[0]}\n"
        f"💎 Алмазов: {user[2]}\n"
        f"👑 VIP: {vip_status}\n"
        f"🪞 Зеркал создано сегодня: {user[5]}\n"
        f"🎬 VIP просмотров сегодня: {user[4]}/5",
        parse_mode="Markdown",
        reply_markup=main_keyboard()
    )
    await call.answer()

# ==================== ПОДДЕРЖКА ====================
@dp.callback_query(F.data == "support")
async def support_menu(call: CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.waiting_support_message)
    await call.message.answer(
        "📩 **НАПИСАТЬ В ПОДДЕРЖКУ**\n\n"
        "Напиши свое сообщение. Оно будет отправлено админам.\n"
        "Мы ответим как можно скорее!\n\n"
        "❌ Для отмены напиши /cancel"
    )
    await call.answer()

@dp.message(UserStates.waiting_support_message)
async def send_support(message: Message, state: FSMContext):
    # Сохраняем сообщение
    c.execute("INSERT INTO support_messages (user_id, username, message, created_at) VALUES (?, ?, ?, ?)",
              (message.from_user.id, message.from_user.username, message.text, datetime.now().isoformat()))
    conn.commit()
    
    # Отправляем всем админам
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                f"📩 **НОВОЕ СООБЩЕНИЕ В ПОДДЕРЖКУ**\n\n"
                f"👤 От: {message.from_user.full_name}\n"
                f"🆔 ID: `{message.from_user.id}`\n"
                f"📝 Сообщение:\n`{message.text}`\n\n"
                f"Ответь: /reply_{message.from_user.id} текст",
                parse_mode="Markdown"
            )
        except:
            pass
    
    await message.answer("✅ Сообщение отправлено! Администраторы скоро ответят.")
    await state.clear()

@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Действие отменено")

# ==================== ВИДЕО/ФОТО ====================
@dp.callback_query(F.data == "watch_video")
async def watch_video(call: CallbackQuery):
    c.execute("SELECT id, file_id FROM videos ORDER BY RANDOM() LIMIT 1")
    video = c.fetchone()
    if video:
        c.execute("UPDATE videos SET views = views + 1 WHERE id = ?", (video[0],))
        conn.commit()
        await call.message.answer_video(video[1], caption="🎬 Наслаждайся просмотром!")
    else:
        await call.message.answer("❌ Видео пока нет. Добавятся позже.")
    await call.answer()

@dp.callback_query(F.data == "watch_photo")
async def watch_photo(call: CallbackQuery):
    c.execute("SELECT id, file_id FROM photos ORDER BY RANDOM() LIMIT 1")
    photo = c.fetchone()
    if photo:
        c.execute("UPDATE photos SET views = views + 1 WHERE id = ?", (photo[0],))
        conn.commit()
        await call.message.answer_photo(photo[1], caption="📸 Красивое фото!")
    else:
        await call.message.answer("❌ Фото пока нет. Добавятся позже.")
    await call.answer()

# ==================== VIP ====================
@dp.callback_query(F.data == "vip_content")
async def vip_content(call: CallbackQuery):
    if not is_vip(call.from_user.id):
        price = c.execute("SELECT value FROM global_settings WHERE key = 'vip_price'").fetchone()[0]
        await call.message.answer(
            f"👑 **VIP КОНТЕНТ**\n\n"
            f"Только для VIP пользователей!\n\n"
            f"🔥 Что дает VIP:\n"
            f"• 5 эксклюзивных видео в день\n"
            f"• +5💎 каждый день\n"
            f"• Доступ к закрытому контенту\n\n"
            f"💰 Цена: {price}💎 на 30 дней\n\n"
            f"💎 Купить VIP: /buy_vip",
            parse_mode="Markdown"
        )
        await call.answer()
        return
    
    user = get_user(call.from_user.id)
    if user[4] >= 5:
        await call.message.answer("❌ Ты уже посмотрел 5 VIP видео сегодня! Приходи завтра.")
        await call.answer()
        return
    
    c.execute("SELECT id, file_id FROM videos WHERE type = 'vip' ORDER BY RANDOM() LIMIT 1")
    video = c.fetchone()
    if video:
        c.execute("UPDATE videos SET views = views + 1 WHERE id = ?", (video[0],))
        c.execute("UPDATE users SET daily_vip_watch = daily_vip_watch + 1 WHERE tg_id = ?", (call.from_user.id,))
        conn.commit()
        await call.message.answer_video(video[1], caption="👑 VIP КОНТЕНТ! Наслаждайся!")
    else:
        await call.message.answer("❌ VIP видео пока нет. Добавятся позже.")
    await call.answer()

@dp.message(Command("buy_vip"))
async def buy_vip(message: Message):
    user = get_user(message.from_user.id)
    price = int(c.execute("SELECT value FROM global_settings WHERE key = 'vip_price'").fetchone()[0])
    
    if user[2] >= price:
        days = int(c.execute("SELECT value FROM global_settings WHERE key = 'vip_days'").fetchone()[0])
        new_expiry = (datetime.now() + timedelta(days=days)).isoformat()
        c.execute("UPDATE users SET diamonds = diamonds - ?, vip_expiry = ? WHERE tg_id = ?",
                  (price, new_expiry, message.from_user.id))
        conn.commit()
        await message.answer(f"✅ Ты купил VIP на {days} дней! Наслаждайся контентом!")
    else:
        await message.answer(f"❌ Не хватает алмазов! Нужно {price}💎, у тебя {user[2]}💎")

# ==================== ЕЖЕДНЕВНЫЙ БОНУС ====================
@dp.callback_query(F.data == "daily_bonus")
async def daily_bonus(call: CallbackQuery):
    user = get_user(call.from_user.id)
    today = date.today().isoformat()
    
    if user[5] == today:
        await call.message.answer("🎁 Ты уже получил бонус сегодня! Приходи завтра.")
        await call.answer()
        return
    
    bonus = 4
    c.execute("UPDATE users SET diamonds = diamonds + ?, last_bonus = ? WHERE tg_id = ?",
              (bonus, today, call.from_user.id))
    conn.commit()
    
    await call.message.answer(f"🎁 ЕЖЕДНЕВНЫЙ БОНУС! Ты получил {bonus}💎")
    await call.answer()

# ==================== МАГАЗИН ====================
@dp.callback_query(F.data == "shop")
async def shop(call: CallbackQuery):
    diamonds = [10, 20, 30, 40, 50, 100]
    kb = InlineKeyboardBuilder()
    for d in diamonds:
        price = c.execute("SELECT value FROM global_settings WHERE key = ?", (f"diamonds_{d}",)).fetchone()[0]
        kb.button(text=f"💎 {d} алмазов - {price}₽", callback_data=f"buy_{d}")
    kb.button(text="🔙 НАЗАД", callback_data="back_to_menu")
    kb.adjust(1)
    
    await call.message.edit_text(
        "💎 **МАГАЗИН АЛМАЗОВ**\n\n"
        "Выбери количество:",
        reply_markup=kb.as_markup()
    )
    await call.answer()

@dp.callback_query(F.data.startswith("buy_"))
async def buy_diamonds(call: CallbackQuery):
    amount = call.data.split("_")[1]
    price = c.execute("SELECT value FROM global_settings WHERE key = ?", (f"diamonds_{amount}",)).fetchone()[0]
    requisites = c.execute("SELECT value FROM global_settings WHERE key = 'requisites'").fetchone()[0]
    
    c.execute("INSERT INTO transactions (user_id, amount, diamonds, status, created_at) VALUES (?, ?, ?, ?, ?)",
              (call.from_user.id, price, amount, "pending", datetime.now().isoformat()))
    conn.commit()
    trans_id = c.lastrowid
    
    await call.message.answer(
        f"💎 **ПОКУПКА {amount} АЛМАЗОВ**\n\n"
        f"💰 Сумма: {price}₽\n"
        f"🆔 ID транзакции: {trans_id}\n\n"
        f"💳 **Реквизиты для оплаты:**\n"
        f"```\n{requisites}\n```\n\n"
        f"📤 После оплаты отправь чек сюда и напиши `/confirm {trans_id}`",
        parse_mode="Markdown"
    )
    await call.answer()

@dp.message(Command("confirm"))
async def confirm_payment(message: Message):
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("❌ Формат: /confirm ID_транзакции")
        return
    
    trans_id = int(parts[1])
    c.execute("SELECT status, diamonds, user_id FROM transactions WHERE id = ?", (trans_id,))
    trans = c.fetchone()
    
    if not trans:
        await message.answer("❌ Транзакция не найдена")
        return
    
    if trans[0] != "pending":
        await message.answer("❌ Эта транзакция уже обработана")
        return
    
    if trans[2] != message.from_user.id:
        await message.answer("❌ Это не твоя транзакция")
        return
    
    c.execute("UPDATE transactions SET status = 'completed' WHERE id = ?", (trans_id,))
    c.execute("UPDATE users SET diamonds = diamonds + ? WHERE tg_id = ?", (trans[1], message.from_user.id))
    conn.commit()
    
    await message.answer(f"✅ Транзакция подтверждена! Ты получил {trans[1]}💎")

# ==================== ПРОМОКОДЫ ====================
@dp.callback_query(F.data == "enter_promocode")
async def enter_promocode_prompt(call: CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.waiting_promocode)
    await call.message.answer("🎟 Введи промокод:")
    await call.answer()

@dp.message(UserStates.waiting_promocode)
async def apply_promocode(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    
    c.execute("SELECT diamonds, uses_left FROM promocodes WHERE code = ?", (code,))
    promo = c.fetchone()
    
    if not promo:
        await message.answer("❌ Промокод не найден")
        await state.clear()
        return
    
    diamonds, uses_left = promo
    
    if uses_left <= 0:
        await message.answer("❌ Промокод уже использован")
        await state.clear()
        return
    
    c.execute("SELECT * FROM used_promocodes WHERE user_id = ? AND code = ?", (message.from_user.id, code))
    if c.fetchone():
        await message.answer("❌ Ты уже использовал этот промокод")
        await state.clear()
        return
    
    c.execute("UPDATE users SET diamonds = diamonds + ? WHERE tg_id = ?", (diamonds, message.from_user.id))
    c.execute("UPDATE promocodes SET uses_left = uses_left - 1 WHERE code = ?", (code,))
    c.execute("INSERT INTO used_promocodes (user_id, code, used_at) VALUES (?, ?, ?)",
              (message.from_user.id, code, datetime.now().isoformat()))
    conn.commit()
    
    await message.answer(f"✅ Промокод активирован! Ты получил {diamonds}💎")
    await state.clear()

# ==================== ЗАДАНИЕ TIKTOK ====================
@dp.callback_query(F.data == "task_tiktok")
async def task_tiktok(call: CallbackQuery):
    await call.message.answer(
        "📱 **ЗАДАНИЕ TikTok**\n\n"
        "1. Открой TikTok\n"
        "2. В поиске напиши: **детское питаниее**\n"
        "3. Найди любого пользователя\n"
        "4. Оставь комментарий: **юз бота лучшее ♥**\n"
        "5. Поставь лайк своему комментарию\n"
        "6. Сделай скриншот\n\n"
        "📸 Отправь скриншот сюда для проверки.\n"
        "За каждые 10 комментариев получишь 50💎!"
    )
    await call.answer()

@dp.message(F.photo)
async def handle_tiktok_screenshot(message: Message):
    # Проверяем задание TikTok
    c.execute("SELECT completed FROM tiktok_tasks WHERE user_id = ?", (message.from_user.id,))
    task = c.fetchone()
    
    if task and task[0] >= 1:
        await message.answer("❌ Ты уже выполнил задание сегодня!")
        return
    
    # Принимаем задание
    bonus = 50
    c.execute("INSERT OR REPLACE INTO tiktok_tasks (user_id, completed) VALUES (?, 1)", (message.from_user.id,))
    c.execute("UPDATE users SET diamonds = diamonds + ? WHERE tg_id = ?", (bonus, message.from_user.id))
    conn.commit()
    
    await message.answer(f"✅ Задание принято! Ты получил {bonus}💎")

# ==================== СОЗДАНИЕ ЗЕРКАЛА ====================
@dp.callback_query(F.data == "create_mirror")
async def create_mirror_start(call: CallbackQuery, state: FSMContext):
    user = get_user(call.from_user.id)
    mirror_price = int(c.execute("SELECT value FROM global_settings WHERE key = 'mirror_price'").fetchone()[0])
    
    if user[2] < mirror_price:
        await call.message.answer(f"❌ Не хватает алмазов! Нужно {mirror_price}💎, у тебя {user[2]}💎")
        await call.answer()
        return
    
    # Проверяем лимит на день
    today = date.today().isoformat()
    max_mirrors = int(c.execute("SELECT value FROM global_settings WHERE key = 'mirror_max_daily'").fetchone()[0])
    
    if user[5] != today:
        c.execute("UPDATE users SET mirrors_created = 0, last_mirror_date = ? WHERE tg_id = ?", (today, call.from_user.id))
        conn.commit()
    
    if user[5] >= max_mirrors:
        await call.message.answer(f"❌ Ты уже создал {max_mirrors} зеркал сегодня! Приходи завтра.")
        await call.answer()
        return
    
    await state.set_state(UserStates.waiting_mirror_token)
    await call.message.answer(
        "🪞 **СОЗДАНИЕ ЗЕРКАЛА**\n\n"
        "Отправь токен нового бота (получи у @BotFather)\n\n"
        "⚠️ Бот должен быть уже создан и не запущен!"
    )
    await call.answer()

@dp.message(UserStates.waiting_mirror_token)
async def save_mirror_token(message: Message, state: FSMContext):
    token = message.text.strip()
    user = get_user(message.from_user.id)
    mirror_price = int(c.execute("SELECT value FROM global_settings WHERE key = 'mirror_price'").fetchone()[0])
    
    # Проверяем токен
    try:
        test_bot = Bot(token=token)
        me = await test_bot.get_me()
        await test_bot.session.close()
    except:
        await message.answer("❌ Неверный токен! Проверь и попробуй снова.")
        return
    
    # Списываем алмазы
    c.execute("UPDATE users SET diamonds = diamonds - ? WHERE tg_id = ?", (mirror_price, message.from_user.id))
    c.execute("UPDATE users SET mirrors_created = mirrors_created + 1 WHERE tg_id = ?", (message.from_user.id,))
    
    # Сохраняем зеркало
    c.execute("INSERT INTO mirrors (bot_token, owner_id, created_at, is_active, channel_to_check, check_subscription) VALUES (?, ?, ?, ?, ?, ?)",
              (token, message.from_user.id, datetime.now().isoformat(), 1, DEFAULT_CHANNEL, 0))
    conn.commit()
    
    await message.answer(
        f"✅ **ЗЕРКАЛО СОЗДАНО!**\n\n"
        f"🤖 Бот: @{me.username}\n"
        f"💎 Потрачено: {mirror_price}💎\n\n"
        f"📁 Файл для запуска создан автоматически.\n"
        f"🔧 Управлять зеркалом можно в админ панели."
    )
    
    # Создаем файл для запуска зеркала
    create_mirror_file(token, me.username)
    
    await state.clear()

def create_mirror_file(token, username):
    """Создает отдельный файл для запуска зеркала"""
    mirror_code = f'''#!/usr/bin/env python3
import asyncio
import sqlite3
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

BOT_TOKEN = "{token}"
DB_PATH = "media_bot.db"

# Подключаемся к той же БД
conn = sqlite3.connect(DB_PATH)
c = conn.cursor()

# Получаем настройки этого зеркала
c.execute("SELECT channel_to_check, check_subscription FROM mirrors WHERE bot_token = ?", (BOT_TOKEN,))
mirror_settings = c.fetchone()
channel_to_check = mirror_settings[0] if mirror_settings else "vipka_solomki"
check_enabled = mirror_settings[1] if mirror_settings else 0

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

async def check_sub(user_id):
    if check_enabled != 1:
        return True
    try:
        member = await bot.get_chat_member(f"@{channel_to_check}", user_id)
        return member.status in ['member', 'administrator', 'creator']
    except:
        return False

@dp.message(Command("start"))
async def start(m: Message):
    if not await check_sub(m.from_user.id):
        await m.answer(f"❌ Подпишись на канал: https://t.me/{channel_to_check}")
        return
    await m.answer("🔥 Зеркало работает! Используй основного бота.")

async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
'''
    
    filename = f"mirrors/mirror_{username}.py"
    with open(filename, "w") as f:
        f.write(mirror_code)
    
    print(f"✅ Создан файл: {filename}")
    print(f"Запусти его командой: python {filename}")

# ==================== АДМИН ПАНЕЛЬ ====================
@dp.message(Command("admin"))
async def admin_login(message: Message, state: FSMContext):
    if message.from_user.id in ADMIN_IDS:
        await state.set_state(AdminStates.waiting_password)
        await message.answer("🔐 Введи пароль админ панели:")
    else:
        await message.answer("⛔ Доступ запрещен")

@dp.message(AdminStates.waiting_password)
async def admin_check_password(message: Message, state: FSMContext):
    if message.text.strip() == ADMIN_PASSWORD:
        c.execute("INSERT INTO admin_logs (tg_id, action, time) VALUES (?, ?, ?)",
                  (message.from_user.id, "Вход в админ панель", datetime.now().isoformat()))
        conn.commit()
        
        await state.clear()
        await message.answer(
            "✅ **АДМИН ПАНЕЛЬ**\n\nВыбери действие:",
            reply_markup=admin_keyboard()
        )
    else:
        await message.answer("❌ Неверный пароль")

@dp.callback_query(F.data == "admin_exit")
async def admin_exit(call: CallbackQuery):
    await call.message.edit_text(
        "🔥 **ГЛАВНОЕ МЕНЮ**",
        reply_markup=main_keyboard()
    )
    await call.answer()

# Статистика
@dp.callback_query(F.data == "admin_stats")
async def admin_stats(call: CallbackQuery):
    c.execute("SELECT COUNT(*) FROM users")
    users = c.fetchone()[0]
    c.execute("SELECT SUM(diamonds) FROM users")
    total_diamonds = c.fetchone()[0] or 0
    c.execute("SELECT COUNT(*) FROM users WHERE vip_expiry > ?", (datetime.now().isoformat(),))
    vip_users = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM videos")
    videos = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM photos")
    photos = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM mirrors WHERE is_active = 1")
    mirrors = c.fetchone()[0]
    
    await call.message.edit_text(
        f"📊 **СТАТИСТИКА**\n\n"
        f"👥 Пользователей: {users}\n"
        f"👑 VIP: {vip_users}\n"
        f"💎 Алмазов в обороте: {total_diamonds}\n"
        f"🎬 Видео: {videos}\n"
        f"📸 Фото: {photos}\n"
        f"🪞 Активных зеркал: {mirrors}",
        reply_markup=admin_keyboard()
    )
    await call.answer()

# Добавление видео
@dp.callback_query(F.data == "admin_add_video")
async def admin_add_video(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_video_upload)
    await call.message.answer("📤 Отправь видео (можно с подписью):\nВ подписи укажи тип: free или vip")
    await call.answer()

@dp.message(AdminStates.waiting_video_upload, F.video)
async def save_video(message: Message, state: FSMContext):
    video_type = message.caption.lower() if message.caption else "free"
    if video_type not in ["free", "vip"]:
        video_type = "free"
    
    c.execute("INSERT INTO videos (file_id, type) VALUES (?, ?)", (message.video.file_id, video_type))
    conn.commit()
    await message.answer(f"✅ Видео добавлено! Тип: {video_type}")
    await state.clear()

# Добавление фото
@dp.callback_query(F.data == "admin_add_photo")
async def admin_add_photo(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_photo_upload)
    await call.message.answer("📤 Отправь фото:")
    await call.answer()

@dp.message(AdminStates.waiting_photo_upload, F.photo)
async def save_photo(message: Message, state: FSMContext):
    c.execute("INSERT INTO photos (file_id) VALUES (?)", (message.photo[-1].file_id,))
    conn.commit()
    await message.answer("✅ Фото добавлено!")
    await state.clear()

# Управление зеркалами
@dp.callback_query(F.data == "admin_mirrors")
async def admin_mirrors(call: CallbackQuery):
    c.execute("SELECT id, bot_token, owner_id, is_active, channel_to_check, check_subscription FROM mirrors")
    mirrors = c.fetchall()
    
    if not mirrors:
        text = "🪞 Зеркал пока нет"
    else:
        text = "🪞 **УПРАВЛЕНИЕ ЗЕРКАЛАМИ**\n\n"
        for m in mirrors:
            status = "✅ АКТИВНО" if m[3] else "❌ ЗАБЛОКИРОВАНО"
            sub_status = "🔘 ВКЛ" if m[5] else "⚪ ВЫКЛ"
            text += f"ID: {m[0]}\nТокен: `{m[1][:20]}...`\nВладелец: {m[2]}\nСтатус: {status}\nПодписка: {sub_status}\nКанал: @{m[4]}\n\n"
    
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ ДОБАВИТЬ ЗЕРКАЛО", callback_data="admin_add_mirror")
    kb.button(text="🔘 ВКЛ/ВЫКЛ ПРОВЕРКУ", callback_data="admin_toggle_mirror_sub")
    kb.button(text="📢 СМЕНИТЬ КАНАЛ", callback_data="admin_change_mirror_channel")
    kb.button(text="❌ ЗАБЛОКИРОВАТЬ", callback_data="admin_block_mirror")
    kb.button(text="🔙 НАЗАД", callback_data="admin_exit")
    kb.adjust(1)
    
    await call.message.edit_text(text, parse_mode="Markdown", reply_markup=kb.as_markup())
    await call.answer()

@dp.callback_query(F.data == "admin_add_mirror")
async def admin_add_mirror(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_new_mirror_token)
    await call.message.answer("📝 Введи токен нового бота:")
    await call.answer()

@dp.message(AdminStates.waiting_new_mirror_token)
async def admin_save_mirror(message: Message, state: FSMContext):
    token = message.text.strip()
    
    try:
        test_bot = Bot(token=token)
        me = await test_bot.get_me()
        await test_bot.session.close()
    except:
        await message.answer("❌ Неверный токен!")
        return
    
    c.execute("INSERT INTO mirrors (bot_token, owner_id, created_at, is_active, channel_to_check, check_subscription) VALUES (?, ?, ?, ?, ?, ?)",
              (token, message.from_user.id, datetime.now().isoformat(), 1, DEFAULT_CHANNEL, 0))
    conn.commit()
    
    await message.answer(f"✅ Зеркало @{me.username} добавлено!")
    await state.clear()

@dp.callback_query(F.data == "admin_toggle_mirror_sub")
async def admin_toggle_mirror_sub(call: CallbackQuery):
    await call.message.answer("Введи ID зеркала из списка выше:")
    await call.answer()

@dp.callback_query(F.data == "admin_change_mirror_channel")
async def admin_change_mirror_channel(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_channel)
    await call.message.answer("📢 Введи ID зеркала и новый канал в формате: ID @channel\nПример: 5 vipka_solomki")
    await call.answer()

@dp.message(AdminStates.waiting_channel)
async def set_mirror_channel(message: Message, state: FSMContext):
    parts = message.text.strip().split()
    if len(parts) != 2:
        await message.answer("❌ Неверный формат! Нужно: ID @channel")
        return
    
    mirror_id, channel = parts[0], parts[1].replace('@', '')
    c.execute("UPDATE mirrors SET channel_to_check = ? WHERE id = ?", (channel, mirror_id))
    conn.commit()
    await message.answer(f"✅ Канал для зеркала {mirror_id} изменен на @{channel}")
    await state.clear()

# Проверка подписки (для текущего бота)
@dp.callback_query(F.data == "admin_toggle_subscription")
async def admin_toggle_subscription(call: CallbackQuery):
    c.execute("SELECT check_subscription FROM mirrors WHERE bot_token = ?", (MAIN_BOT_TOKEN,))
    current = c.fetchone()
    
    if current:
        new_value = 0 if current[0] == 1 else 1
        c.execute("UPDATE mirrors SET check_subscription = ? WHERE bot_token = ?", (new_value, MAIN_BOT_TOKEN))
    else:
        c.execute("INSERT INTO mirrors (bot_token, owner_id, created_at, check_subscription) VALUES (?, ?, ?, ?)",
                  (MAIN_BOT_TOKEN, call.from_user.id, datetime.now().isoformat(), 1))
        new_value = 1
    
    conn.commit()
    status = "ВКЛЮЧЕНА" if new_value == 1 else "ВЫКЛЮЧЕНА"
    await call.message.answer(f"🔘 Проверка подписки {status}!")
    await call.answer()

# Сообщения в поддержку (админ)
@dp.callback_query(F.data == "admin_support_messages")
async def admin_support_messages(call: CallbackQuery):
    c.execute("SELECT id, user_id, username, message, created_at, is_read FROM support_messages ORDER BY id DESC LIMIT 20")
    messages = c.fetchall()
    
    if not messages:
        await call.message.answer("📩 Нет новых сообщений")
    else:
        text = "📩 **ПОСЛЕДНИЕ СООБЩЕНИЯ**\n\n"
        for msg in messages:
            status = "🆕" if not msg[5] else "✅"
            text += f"{status} От: @{msg[2] or msg[1]}\n📝 {msg[3][:50]}...\n🆔 ID: {msg[0]}\n\n"
    
    kb = InlineKeyboardBuilder()
    kb.button(text="📝 ОТВЕТИТЬ", callback_data="admin_reply_support")
    kb.button(text="🔙 НАЗАД", callback_data="admin_exit")
    kb.adjust(1)
    
    await call.message.edit_text(text, parse_mode="Markdown", reply_markup=kb.as_markup())
    await call.answer()

# Цены и остальное (как в предыдущей версии)
@dp.callback_query(F.data == "admin_prices")
async def admin_prices(call: CallbackQuery):
    kb = InlineKeyboardBuilder()
    kb.button(text="💎 10 алмазов", callback_data="price_10")
    kb.button(text="💎 20 алмазов", callback_data="price_20")
    kb.button(text="💎 30 алмазов", callback_data="price_30")
    kb.button(text="💎 40 алмазов", callback_data="price_40")
    kb.button(text="💎 50 алмазов", callback_data="price_50")
    kb.button(text="💎 100 алмазов", callback_data="price_100")
    kb.button(text="🪞 Цена зеркала", callback_data="price_mirror")
    kb.button(text="🔙 НАЗАД", callback_data="admin_exit")
    kb.adjust(2)
    
    await call.message.edit_text(
        "💰 **УПРАВЛЕНИЕ ЦЕНАМИ**\n\nВыбери что изменить:",
        reply_markup=kb.as_markup()
    )
    await call.answer()

@dp.callback_query(F.data.startswith("price_"))
async def edit_price(call: CallbackQuery, state: FSMContext):
    key = call.data.replace("price_", "diamonds_")
    await state.update_data(price_key=key)
    await state.set_state(AdminStates.waiting_diamond_price)
    await call.message.answer("💰 Введи новую цену в рублях:")
    await call.answer()

@dp.callback_query(F.data == "price_mirror")
async def edit_mirror_price(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_mirror_price)
    await call.message.answer("🪞 Введи новую цену зеркала в алмазах:")
    await call.answer()

@dp.message(AdminStates.waiting_diamond_price)
async def set_diamond_price(message: Message, state: FSMContext):
    try:
        price = int(message.text.strip())
        data = await state.get_data()
        c.execute("UPDATE global_settings SET value = ? WHERE key = ?", (price, data['price_key']))
        conn.commit()
        await message.answer(f"✅ Цена обновлена!")
    except:
        await message.answer("❌ Введи число")
    await state.clear()

@dp.message(AdminStates.waiting_mirror_price)
async def set_mirror_price(message: Message, state: FSMContext):
    try:
        price = int(message.text.strip())
        c.execute("UPDATE global_settings SET value = ? WHERE key = 'mirror_price'", (price,))
        conn.commit()
        await message.answer(f"✅ Цена зеркала обновлена: {price}💎")
    except:
        await message.answer("❌ Введи число")
    await state.clear()

@dp.callback_query(F.data == "admin_requisites")
async def edit_requisites(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_requisites)
    current = c.execute("SELECT value FROM global_settings WHERE key = 'requisites'").fetchone()[0]
    await call.message.answer(
        f"💳 **ТЕКУЩИЕ РЕКВИЗИТЫ:**\n```\n{current}\n```\n\n"
        f"📝 Введи новые реквизиты (можно многострочные):",
        parse_mode="Markdown"
    )
    await call.answer()

@dp.message(AdminStates.waiting_requisites)
async def set_requisites(message: Message, state: FSMContext):
    c.execute("UPDATE global_settings SET value = ? WHERE key = 'requisites'", (message.text.strip(),))
    conn.commit()
    await message.answer("✅ Реквизиты обновлены!")
    await state.clear()

@dp.callback_query(F.data == "admin_vip_price")
async def edit_vip_price(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_vip_price)
    current = c.execute("SELECT value FROM global_settings WHERE key = 'vip_price'").fetchone()[0]
    await call.message.answer(f"👑 Текущая цена VIP: {current}💎\n\nВведи новую цену:")
    await call.answer()

@dp.message(AdminStates.waiting_vip_price)
async def set_vip_price(message: Message, state: FSMContext):
    try:
        price = int(message.text.strip())
        c.execute("UPDATE global_settings SET value = ? WHERE key = 'vip_price'", (price,))
        conn.commit()
        await message.answer(f"✅ Цена VIP обновлена: {price}💎")
    except:
        await message.answer("❌ Введи число")
    await state.clear()

@dp.callback_query(F.data == "admin_promocodes")
async def admin_promocodes(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_promocode)
    await call.message.answer(
        "🎟 **СОЗДАНИЕ ПРОМОКОДА**\n\n"
        "Введи данные в формате:\n"
        "`название_промокода количество_алмазов количество_использований`\n\n"
        "Пример: `BONUS100 100 50`"
    )
    await call.answer()

@dp.message(AdminStates.waiting_promocode)
async def create_promocode(message: Message, state: FSMContext):
    parts = message.text.strip().split()
    if len(parts) != 3:
        await message.answer("❌ Неверный формат! Нужно: код алмазы лимит")
        return
    
    code, diamonds, uses = parts[0].upper(), int(parts[1]), int(parts[2])
    
    c.execute("INSERT INTO promocodes (code, diamonds, uses_left, created_by, created_at) VALUES (?, ?, ?, ?, ?)",
              (code, diamonds, uses, message.from_user.id, datetime.now().isoformat()))
    conn.commit()
    
    await message.answer(f"✅ Промокод создан!\n\n🎟 Код: `{code}`\n💎 Алмазов: {diamonds}\n📊 Использований: {uses}")
    await state.clear()

@dp.callback_query(F.data == "admin_broadcast")
async def admin_broadcast(call: CallbackQuery, state: FSMContext):
    await state.set_state(AdminStates.waiting_broadcast)
    await call.message.answer("📢 Введи текст рассылки (можно с форматированием):")
    await call.answer()

@dp.message(AdminStates.waiting_broadcast)
async def send_broadcast(message: Message, state: FSMContext):
    text = message.text
    
    c.execute("INSERT INTO broadcast_queue (message, status, created_at) VALUES (?, ?, ?)",
              (text, "pending", datetime.now().isoformat()))
    conn.commit()
    
    c.execute("SELECT tg_id FROM users")
    users = c.fetchall()
    
    sent = 0
    for user in users:
        try:
            await bot.send_message(user[0], text, parse_mode="Markdown")
            sent += 1
        except:
            pass
        await asyncio.sleep(0.05)
    
    c.execute("UPDATE broadcast_queue SET sent_to = ?, status = 'completed' WHERE id = (SELECT MAX(id) FROM broadcast_queue)",
              (sent,))
    conn.commit()
    
    await message.answer(f"✅ Рассылка отправлена {sent} пользователям!")
    await state.clear()

# ==================== ЗАПУСК ====================
async def main():
    print("🔥 MEDIA BOT v6.0 ЗАПУЩЕН!")
    print(f"🤖 Бот: @{(await bot.get_me()).username}")
    print(f"📊 Админы: {ADMIN_IDS}")
    print(f"🔘 Проверка подписки: {'ВКЛ' if get_mirror_settings()[1] == 1 else 'ВЫКЛ'}")
    print(f"📢 Канал: @{get_mirror_settings()[0]}")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())