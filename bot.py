import asyncio
import json
import logging
import os
import re
from datetime import UTC, datetime, timedelta, timezone

from aiogram import Bot, Dispatcher
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup
from dotenv import load_dotenv
from redis.asyncio import Redis
from redis.exceptions import RedisError

from rate_limiter import HISTORY_SIZE, LIMITS, RateLimiter


HELP = (
    "/start — botni ishga tushirish\n"
    "/profile — profilingizni ko‘rish\n"
    "/search <so‘z> — katalogdan qidirish\n"
    "/order <mahsulot> — namuna buyurtmasini saqlash\n"
    "/stats [sahifa] — so‘rovlar tarixini ko‘rish\n"
    "/help — yordam"
)
ADMIN_HELP = (
    "/setlimit <Telegram ID> <buyruq yoki message> <son>\n"
    "/block <Telegram ID>\n"
    "/stats user <Telegram ID> [sahifa]"
)
ADMIN_COMMANDS = {"setlimit", "block"}
PRODUCTS = ("Laptop", "Phone", "Tablet")
MENU_ACTIONS = {
    "👤 Profil": "profile",
    "🔎 Qidiruv": "search",
    "🛒 Buyurtma": "order",
    "📊 Statistika": "stats",
    "❔ Yordam": "help",
}
MENU = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text=label) for label in list(MENU_ACTIONS)[offset:offset + 2]]
        for offset in range(0, len(MENU_ACTIONS), 2)
    ],
    resize_keyboard=True,
)
PAGE_SIZE = 10
TASHKENT = timezone(timedelta(hours=5), "Toshkent")
STATUSES = {
    "allowed": "Qabul qilindi",
    "limited": "Limitdan oshdi",
    "blocked": "Blok sababli rad etildi",
}


def telegram_id(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,16}", value):
        raise ValueError
    user_id = int(value)
    if not 0 < user_id < 2**52:
        raise ValueError
    return user_id


async def show_stats(message: Message, limiter: RateLimiter, user_id: int, args: str, admin: bool):
    parts = args.split()
    try:
        if parts[:1] == ["user"]:
            if not admin:
                await message.answer("Bu buyruq faqat administrator uchun.")
                return
            user_id = telegram_id(parts[1])
            parts = parts[2:]
        if len(parts) > 1 or (parts and not re.fullmatch(r"[0-9]{1,2}", parts[0])):
            raise ValueError
        page = int(parts[0]) if parts else 1
        if not 1 <= page <= HISTORY_SIZE // PAGE_SIZE:
            raise ValueError
    except (IndexError, ValueError):
        hint = "\n/stats user <Telegram ID> [sahifa]" if admin else ""
        await message.answer(f"Foydalanish: /stats [1–10]{hint}")
        return

    totals, history = await limiter.stats(user_id, (page - 1) * PAGE_SIZE, PAGE_SIZE)
    lines = [f"Telegram ID: {user_id}"]
    lines.extend(f"{label}: {totals.get(status, 0)}" for status, label in STATUSES.items())
    lines.append(f"\nSo‘rovlar tarixi · {page}-sahifa · Toshkent vaqti")
    for record in history:
        entry = json.loads(record)
        timestamp = datetime.fromtimestamp(entry["time"], UTC).astimezone(TASHKENT)
        lines.append(f"{timestamp:%d.%m.%Y %H:%M:%S} · {entry['action']} · {STATUSES[entry['status']]}")
    if not history:
        lines.append("Bu sahifada so‘rovlar yo‘q.")
    await message.answer("\n".join(lines))


async def manage_user(message: Message, limiter: RateLimiter, command: str, args: str):
    parts = args.split()
    if command == "block":
        try:
            target, = parts
            user_id = telegram_id(target)
        except ValueError:
            await message.answer("Foydalanish: /block <Telegram ID>")
            return
        await limiter.block(user_id)
        await message.answer(f"{user_id} foydalanuvchi 5 daqiqaga bloklandi.")
        return

    try:
        target, action, count = parts
        user_id = telegram_id(target)
        action = action.removeprefix("/")
        if action not in LIMITS or action == "admin" or not re.fullmatch(r"[0-9]{1,4}", count):
            raise ValueError
        count = int(count)
    except ValueError:
        await message.answer(
            "Foydalanish: /setlimit <Telegram ID> <buyruq yoki message> <son>\n"
            "Standart limitni tiklash uchun son o‘rniga 0 yozing."
        )
        return
    await limiter.set_limit(user_id, action, count)
    default, seconds = LIMITS[action]
    await message.answer(f"{user_id} · {action} · {seconds} soniyada {count or default} ta so‘rov.")


def create_dispatcher(limiter: RateLimiter, admin_ids: set[int], bot_username: str) -> Dispatcher:
    dispatcher = Dispatcher()

    @dispatcher.message()
    async def handle(message: Message):
        user = message.from_user
        if user is None or user.is_bot:
            return
        admin = user.id in admin_ids
        command, args = MENU_ACTIONS.get(message.text, ""), ""
        if (
            message.text and message.entities
            and message.entities[0].type == "bot_command"
            and message.entities[0].offset == 0
        ):
            parts = message.text.split(maxsplit=1)
            command, _, mention = parts[0][1:].partition("@")
            if mention and mention.casefold() != bot_username.casefold():
                return
            args = parts[1].strip() if len(parts) > 1 else ""
        action = command if command in LIMITS and command not in {"message", "admin"} else "message"
        if admin and command in ADMIN_COMMANDS:
            action = "admin"

        try:
            status, wait = await limiter.check(user.id, action)
            if status == "blocked":
                await message.answer(f"Siz vaqtinchalik bloklangansiz. {wait} soniyadan keyin qayta urinib ko‘ring.")
            elif status == "limited":
                await message.answer(
                    f"Siz juda ko‘p so‘rov yubordingiz. Iltimos, {wait} soniyadan keyin qayta urinib ko‘ring!"
                )
            elif command in ADMIN_COMMANDS:
                if admin:
                    await manage_user(message, limiter, command, args)
                else:
                    await message.answer("Bu buyruq faqat administrator uchun.")
            elif command == "start":
                await message.answer("Assalomu alaykum! Quyidagi menyudan xizmatni tanlang.", reply_markup=MENU)
            elif command == "help":
                await message.answer(f"{HELP}\n\n{ADMIN_HELP}" if admin else HELP, reply_markup=MENU)
            elif command == "profile":
                await message.answer(f"Ism: {user.full_name}\nTelegram ID: {user.id}")
            elif command == "search":
                matches = [product for product in PRODUCTS if args.casefold() in product.casefold()]
                result = ", ".join(matches) or "Mahsulot topilmadi."
                await message.answer(result if args else "Foydalanish: /search <so‘z>")
            elif command == "order":
                product = next((item for item in PRODUCTS if item.casefold() == args.casefold()), None)
                if product:
                    order_id = f"{message.chat.id}-{message.message_id}"
                    await limiter.redis.hset(f"{limiter.user_key(user.id)}:orders", order_id, product)
                    await message.answer(f"Namuna buyurtmasi saqlandi. Buyurtma {order_id} · {product}")
                else:
                    await message.answer(f"Foydalanish: /order <mahsulot>\nMahsulotlar: {', '.join(PRODUCTS)}")
            elif command == "stats":
                await show_stats(message, limiter, user.id, args, admin)
            elif command:
                await message.answer("Buyruq topilmadi. Buyruqlar ro‘yxati uchun /help ni yuboring.")
            else:
                await message.answer("Xabaringiz qabul qilindi.")
        except RedisError:
            logging.exception("Redis so‘rovini bajarib bo‘lmadi")
            await message.answer("Xizmat vaqtincha ishlamayapti. Keyinroq qayta urinib ko‘ring.")

    return dispatcher


async def main():
    load_dotenv()
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("BOT_TOKEN ni .env faylida belgilang.")
    try:
        admin_ids = {telegram_id(value.strip()) for value in os.getenv("ADMIN_IDS", "").split(",") if value.strip()}
    except ValueError:
        raise SystemExit("ADMIN_IDS qiymatiga vergul bilan ajratilgan Telegram ID raqamlarini kiriting.") from None

    async with Bot(token=token) as bot, Redis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True,
        socket_connect_timeout=3, socket_timeout=3,
    ) as redis:
        try:
            await redis.ping()
        except RedisError:
            raise SystemExit("Redis bilan bog‘lanib bo‘lmadi. REDIS_URL ni tekshiring.") from None
        identity = await bot.me()
        limiter = RateLimiter(redis, f"telegram:{identity.id}")
        dispatcher = create_dispatcher(limiter, admin_ids, identity.username)
        await dispatcher.start_polling(bot, close_bot_session=False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
