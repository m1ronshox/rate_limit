import asyncio
import os
import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

from aiogram import Bot
from aiogram.types import Chat, Message, MessageEntity, Update, User
from redis.asyncio import Redis

from bot import create_dispatcher
from rate_limiter import LIMITS, RateLimiter


class BotIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.url = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/0")
        self.redis = Redis.from_url(self.url, decode_responses=True, socket_connect_timeout=2)
        self.addAsyncCleanup(self.redis.aclose)
        await self.redis.ping()
        self.namespace = f"test:telegram:{uuid4().hex}"
        self.limiter = RateLimiter(self.redis, self.namespace)
        self.addAsyncCleanup(self.remove_test_keys)

    async def remove_test_keys(self):
        keys = [key async for key in self.redis.scan_iter(match=f"{self.namespace}:*")]
        if keys:
            await self.redis.delete(*keys)

    async def test_required_limits_and_sixty_second_expiry(self):
        for action in ("search", "order", "start", "profile", "message"):
            count, duration = LIMITS[action]
            for _ in range(count):
                self.assertEqual(await self.limiter.check(1, action), ("allowed", 0))
            status, wait = await self.limiter.check(1, action)
            self.assertEqual(status, "limited")
            self.assertGreaterEqual(wait, duration - 1)
            self.assertLessEqual(wait, duration)
            self.assertEqual(await self.limiter.check(2, action), ("allowed", 0))

        # A new bot process reconnects to Redis using the same namespace.
        async with Redis.from_url(self.url, decode_responses=True) as connection:
            restarted = RateLimiter(connection, self.namespace)
            self.assertEqual((await restarted.check(1, "search"))[0], "limited")
            await asyncio.sleep(60)
            self.assertEqual(await restarted.check(1, "search"), ("allowed", 0))

    async def test_parallel_requests_and_user_isolation(self):
        user_ids = [11, 12, 13]
        results = await asyncio.gather(*(
            self.limiter.check(user_id, "search")
            for _ in range(12) for user_id in user_ids
        ))
        for index, user_id in enumerate(user_ids):
            statuses = [status for status, _ in results[index::len(user_ids)]]
            self.assertEqual(statuses.count("allowed"), 5)
            self.assertEqual(statuses.count("limited"), 7)
            totals, records = await self.limiter.stats(user_id, 0, 12)
            self.assertEqual(totals, {"allowed": "5", "limited": "7"})
            self.assertEqual(len(records), 12)

    async def test_telegram_handlers_and_admin_permissions(self):
        dispatcher = create_dispatcher(self.limiter, {99}, "demo_bot")
        async with Bot("123456:TEST") as bot:
            bot.session.make_request = AsyncMock(return_value=True)

            async def send(user_id, text):
                entities = []
                if text.startswith("/"):
                    entities = [MessageEntity(type="bot_command", offset=0, length=len(text.split()[0]))]
                bot.session.make_request.reset_mock()
                update_id = send.update_id
                send.update_id += 1
                await dispatcher.feed_update(bot, Update(update_id=update_id, message=Message(
                    message_id=update_id, date=datetime.now(UTC), chat=Chat(id=user_id, type="private"),
                    from_user=User(id=user_id, is_bot=False, first_name="Test"), text=text, entities=entities,
                )))
                call = bot.session.make_request.call_args
                return call.args[1].text if call else None

            send.update_id = 1
            await send(10, "/start")
            keyboard = bot.session.make_request.call_args.args[1].reply_markup.keyboard
            self.assertIn("👤 Profil", [button.text for row in keyboard for button in row])
            self.assertIn("Telegram ID: 10", await send(10, "👤 Profil"))
            self.assertIn("/search <so‘z>", await send(11, "🔎 Qidiruv"))
            self.assertIn("/order <mahsulot>", await send(11, "🛒 Buyurtma"))
            self.assertIsNone(await send(10, "/search@another_bot lap"))
            self.assertIn("administrator", await send(10, "/setlimit 10 search 1"))
            self.assertIn("1 ta", await send(99, "/setlimit 10 /search 1"))
            self.assertEqual(await send(10, "/search@demo_bot lap"), "Laptop")
            self.assertIn("juda ko‘p", await send(10, "/search lap"))
            self.assertIn("5 ta", await send(99, "/setlimit 10 search 0"))
            self.assertIn("saqlandi", await send(10, "/order Laptop"))
            self.assertIn("Limitdan oshdi: 1", await send(10, "/stats"))
            self.assertIn("administrator", await send(10, "/stats user 99"))
            self.assertIn("5 daqiqaga", await send(99, "/block 10"))
            ttl = await self.redis.ttl(f"{self.limiter.user_key(10)}:block")
            self.assertGreaterEqual(ttl, 299)
            self.assertLessEqual(ttl, 300)
            self.assertIn("bloklangansiz", await send(10, "Salom"))
            self.assertIn("Blok sababli rad etildi: 1", await send(99, "/stats user 10"))
            # Shorten the test key's TTL to exercise the same automatic expiration.
            await self.redis.pexpire(f"{self.limiter.user_key(10)}:block", 10)
            await asyncio.sleep(0.05)
            self.assertIn("qabul qilindi", await send(10, "Salom"))
