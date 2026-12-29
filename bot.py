import asyncio
import logging
import os
import sqlite3
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)
from dotenv import load_dotenv

from catalog import SERVICES

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID_RAW = os.getenv("ADMIN_ID", "").strip()
DB_PATH = os.getenv("DB_PATH", "orders.sqlite3")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN. Заполните .env по примеру .env.example.")

try:
    ADMIN_ID = int(ADMIN_ID_RAW) if ADMIN_ID_RAW else 0
except ValueError as exc:
    raise RuntimeError("ADMIN_ID должен быть числом Telegram user ID.") from exc

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def db_connect():
    return sqlite3.connect(DB_PATH)


def init_db():
    with db_connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                service_id TEXT NOT NULL,
                service_title TEXT NOT NULL,
                amount INTEGER NOT NULL,
                currency TEXT NOT NULL,
                telegram_charge_id TEXT UNIQUE,
                status TEXT NOT NULL DEFAULT 'paid',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def main_menu():
    rows = [
        [InlineKeyboardButton(text="🛍 Каталог услуг", callback_data="catalog")],
        [InlineKeyboardButton(text="ℹ️ Как это работает", callback_data="about")],
        [InlineKeyboardButton(text="📦 Мои заказы", callback_data="my_orders")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def catalog_keyboard():
    rows = []
    for service_id, service in SERVICES.items():
        rows.append([
            InlineKeyboardButton(
                text=f"{service['title']} — {service['price']} ⭐",
                callback_data=f"service:{service_id}",
            )
        ])
    rows.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "👋 Привет! Это «Вовчик» — магазин услуг для развития TikTok.\n\n"
        "Здесь можно заказать аудит профиля, контент-план или консультацию. "
        "Оплата — Telegram Stars.",
        reply_markup=main_menu(),
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(
        "Команды:\n/start — главное меню\n/help — помощь\n"
        "Администратору: /orders — последние заказы."
    )


@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery):
    await callback.message.edit_text("Главное меню 👇", reply_markup=main_menu())
    await callback.answer()


@dp.callback_query(F.data == "catalog")
async def show_catalog(callback: CallbackQuery):
    await callback.message.edit_text(
        "🛍 Выбери услугу:\n\nВсе услуги выполняются вручную или через согласованные рекламные инструменты.",
        reply_markup=catalog_keyboard(),
    )
    await callback.answer()


@dp.callback_query(F.data == "about")
async def about(callback: CallbackQuery):
    await callback.message.edit_text(
        "ℹ️ Как это работает\n\n"
        "1. Выбираешь услугу.\n"
        "2. Оплачиваешь её Telegram Stars.\n"
        "3. Администратор связывается с тобой для уточнения деталей.\n\n"
        "Мы не используем ботов для искусственной накрутки подписчиков или активности.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🛍 Каталог", callback_data="catalog")],
            [InlineKeyboardButton(text="⬅️ В меню", callback_data="home")],
        ]),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("service:"))
async def service_details(callback: CallbackQuery):
    service_id = callback.data.split(":", 1)[1]
    service = SERVICES.get(service_id)
    if not service:
        await callback.answer("Услуга не найдена.", show_alert=True)
        return

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Оплатить {service['price']} ⭐", callback_data=f"buy:{service_id}")],
        [InlineKeyboardButton(text="⬅️ К услугам", callback_data="catalog")],
    ])
    await callback.message.edit_text(
        f"**{service['title']}**\n\n{service['description']}\n\n"
        f"Стоимость: {service['price']} ⭐",
        reply_markup=keyboard,
        parse_mode="Markdown",
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy_service(callback: CallbackQuery):
    service_id = callback.data.split(":", 1)[1]
    service = SERVICES.get(service_id)
    if not service:
        await callback.answer("Услуга не найдена.", show_alert=True)
        return

    await bot.send_invoice(
        chat_id=callback.from_user.id,
        title=service["title"][:32],
        description=service["description"][:255],
        payload=f"service:{service_id}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=service["title"][:32], amount=service["price"])],
    )
    await callback.answer("Счёт отправлен в личные сообщения.")


@dp.pre_checkout_query()
async def pre_checkout(pre_checkout_query: PreCheckoutQuery):
    payload = pre_checkout_query.invoice_payload
    if not payload.startswith("service:") or payload.split(":", 1)[1] not in SERVICES:
        await pre_checkout_query.answer(ok=False, error_message="Эта услуга больше недоступна.")
        return
    await pre_checkout_query.answer(ok=True)


@dp.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    payload = payment.invoice_payload
    service_id = payload.split(":", 1)[1] if payload.startswith("service:") else ""
    service = SERVICES.get(service_id)

    if not service:
        await message.answer("Оплата получена, но заказ требует проверки. Напиши администратору.")
        logger.error("Unknown payment payload: %s", payload)
        return

    username = message.from_user.username or ""
    created_at = datetime.now(timezone.utc).isoformat()
    with db_connect() as conn:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO orders
            (user_id, username, service_id, service_title, amount, currency,
             telegram_charge_id, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'paid', ?)
            """,
            (
                message.from_user.id,
                username,
                service_id,
                service["title"],
                payment.total_amount,
                payment.currency,
                payment.telegram_payment_charge_id,
                created_at,
            ),
        )
        conn.commit()
        order_id = cursor.lastrowid

    await message.answer(
        f"✅ Оплата получена! Заказ №{order_id or 'принят'}.\n"
        "Администратор скоро свяжется с тобой для выполнения услуги."
    )

    if ADMIN_ID:
        await bot.send_message(
            ADMIN_ID,
            "🆕 Новый оплаченный заказ\n"
            f"Заказ: #{order_id or 'повторный платёж'}\n"
            f"Услуга: {service['title']}\n"
            f"Сумма: {payment.total_amount} {payment.currency}\n"
            f"Покупатель: @{username if username else 'без username'} "
            f"(ID {message.from_user.id})",
        )


@dp.callback_query(F.data == "my_orders")
async def my_orders(callback: CallbackQuery):
    with db_connect() as conn:
        rows = conn.execute(
            """
            SELECT id, service_title, amount, currency, status, created_at
            FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT 10
            """,
            (callback.from_user.id,),
        ).fetchall()

    if not rows:
        text = "У тебя пока нет заказов."
    else:
        lines = ["📦 Твои последние заказы:"]
        for order_id, title, amount, currency, status, created_at in rows:
            lines.append(f"\n#{order_id} — {title}\n{amount} {currency} · {status}")
        text = "\n".join(lines)

    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ В меню", callback_data="home")]
        ]),
    )
    await callback.answer()


@dp.message(Command("orders"))
async def admin_orders(message: Message):
    if not ADMIN_ID or message.from_user.id != ADMIN_ID:
        await message.answer("Эта команда доступна только администратору.")
        return

    with db_connect() as conn:
        rows = conn.execute(
            """
            SELECT id, user_id, username, service_title, amount, currency, status, created_at
            FROM orders ORDER BY id DESC LIMIT 20
            """
        ).fetchall()

    if not rows:
        await message.answer("Заказов пока нет.")
        return

    lines = ["📋 Последние заказы:"]
    for order in rows:
        order_id, user_id, username, title, amount, currency, status, created_at = order
        customer = f"@{username}" if username else str(user_id)
        lines.append(f"\n#{order_id} · {customer}\n{title}\n{amount} {currency} · {status}")
    await message.answer("\n".join(lines))


async def main():
    init_db()
    logger.info("Bot is starting")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
