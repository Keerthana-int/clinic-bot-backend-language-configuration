import json
from typing import Any, Optional
import redis.asyncio as redis
from infrastructure.cache.interface import CacheInterface
from infrastructure.config import Config
from infrastructure.logger import logger

class RedisCache(CacheInterface):
    """
    Unified Redis cache implementation.
    Handles connections to Redis, DragonflyDB, KeyDB etc.
    """
    def __init__(self):
        cache_type = (Config.CACHE_TYPE or "").lower()
        
        # Determine Connection URL
        # 1) Prefer explicit CACHE_URL (same pattern as AIMR API)
        if Config.CACHE_URL:
            self.cache_url = Config.CACHE_URL
        # 2) Fallback to REMOTE_CACHE_URL if provided
        elif Config.REMOTE_CACHE_URL:
            self.cache_url = Config.REMOTE_CACHE_URL
        elif cache_type in ["redis", "dragon_fly"] and Config.CACHE_HOST:
            # Fallback to constructing from parts if full URL not provided.
            # Only include password segment when a non-empty password is configured.
            # Treat "null"/"none" (common from secrets) as empty → no AUTH.
            raw_password = (Config.CACHE_PASSWORD or "").strip()
            password = "" if raw_password.lower() in ("null", "none") else raw_password
            if password:
                self.cache_url = (
                    f"redis://:{password}@{Config.CACHE_HOST}:{Config.CACHE_PORT}/{Config.CACHE_DB}"
                )
            else:
                self.cache_url = (
                    f"redis://{Config.CACHE_HOST}:{Config.CACHE_PORT}/{Config.CACHE_DB}"
                )
        else:
            # Local default (primarily for local development)
            self.cache_url = "redis://localhost:6379"
        
        try:
            log_host = self.cache_url.split('@')[-1]
        except:
            log_host = "External Host"
            
        logger.info(f"[RedisCache] Connecting to {log_host} (Type: {cache_type})")
        self.client = redis.from_url(self.cache_url, decode_responses=True)

    async def set(self, key: str, data: Any, ttl: int = 3600) -> bool:
        try:
            if isinstance(data, (dict, list)):
                data = json.dumps(data)
            await self.client.set(key, data, ex=ttl)
            return True
        except Exception as e:
            logger.error(f"[RedisCache] Error set: {e}")
            return False

    async def get(self, key: str) -> Optional[Any]:
        try:
            logger.info(f"DEBUG: client type={type(self.client)}, get method type={type(self.client.get)}")
            data = await self.client.get(key)
            if data:
                try:
                    return json.loads(data)
                except (json.JSONDecodeError, TypeError):
                    return data
            return None
        except Exception as e:
            logger.error(f"[RedisCache] Error get: {e}", exc_info=True)
            return None

    async def clear(self) -> bool:
        try:
            await self.client.flushdb()
            return True
        except Exception as e:
            logger.error(f"[RedisCache] Error clear: {e}")
            return False

    async def clear_by_key(self, key: str) -> bool:
        try:
            await self.client.delete(key)
            return True
        except Exception as e:
            logger.error(f"[RedisCache] Error clear_by_key: {e}")
            return False

    async def has_key(self, key: str) -> bool:
        try:
            return await self.client.exists(key) > 0
        except Exception as e:
            logger.error(f"[RedisCache] Error has_key: {e}")
            return False

    async def close(self):
        try:
            await self.client.aclose()
            logger.info("[RedisCache] Connection closed.")
        except Exception as e:
            logger.error(f"[RedisCache] Error closing connection: {e}")
