from uuid import uuid4

from redis.asyncio import Redis


LIMITS = {
    "start": (2, 10),
    "profile": (3, 10),
    "search": (5, 60),
    "order": (2, 60),
    "message": (5, 10),
    "help": (5, 10),
    "stats": (5, 10),
    "admin": (10, 10),
}
HISTORY_SIZE = 100
BLOCK_SECONDS = 300

# A single Redis operation checks the block, admits the request and records the result.
CHECK = """
local window, overrides, block, totals, history = unpack(KEYS)
local action, default_limit, seconds, request_id, history_size = unpack(ARGV)
local duration = tonumber(seconds) * 1000
local limit = tonumber(redis.call('HGET', overrides, action) or default_limit)
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local wait = redis.call('PTTL', block)
local status = 'blocked'

if wait < 0 then
    redis.call('ZREMRANGEBYSCORE', window, '-inf', now - duration)
    local count = redis.call('ZCARD', window)
    if count >= limit then
        local index = count - limit
        local next_slot = redis.call('ZRANGE', window, index, index, 'WITHSCORES')
        wait = tonumber(next_slot[2]) + duration - now
        status = 'limited'
    else
        redis.call('ZADD', window, now, request_id)
        redis.call('PEXPIRE', window, duration)
        wait = 0
        status = 'allowed'
    end
end

redis.call('HINCRBY', totals, status, 1)
redis.call('LPUSH', history, cjson.encode({time = tonumber(time[1]), action = action, status = status}))
redis.call('LTRIM', history, 0, tonumber(history_size) - 1)
if status == 'allowed' then
    return {status, 0}
end
return {status, math.max(1, math.ceil(wait / 1000))}
"""


class RateLimiter:
    def __init__(self, redis: Redis, namespace: str):
        self.redis = redis
        self.namespace = namespace
        self.check_script = redis.register_script(CHECK)

    def user_key(self, user_id: int) -> str:
        return f"{self.namespace}:{{{user_id}}}"

    async def check(self, user_id: int, action: str) -> tuple[str, int]:
        limit, seconds = LIMITS[action]
        user = self.user_key(user_id)
        status, wait = await self.check_script(
            keys=[
                f"{user}:window:{action}", f"{user}:overrides", f"{user}:block",
                f"{user}:totals", f"{user}:history",
            ],
            args=[action, limit, seconds, uuid4().hex, HISTORY_SIZE],
        )
        return status, wait

    async def set_limit(self, user_id: int, action: str, count: int) -> None:
        key = f"{self.user_key(user_id)}:overrides"
        if count == 0:
            await self.redis.hdel(key, action)
        else:
            await self.redis.hset(key, action, count)

    async def block(self, user_id: int) -> None:
        await self.redis.set(f"{self.user_key(user_id)}:block", 1, ex=BLOCK_SECONDS)

    async def stats(self, user_id: int, offset: int, size: int):
        user = self.user_key(user_id)
        async with self.redis.pipeline() as pipe:
            pipe.hgetall(f"{user}:totals")
            pipe.lrange(f"{user}:history", offset, offset + size - 1)
            totals, history = await pipe.execute()
        return totals, history
