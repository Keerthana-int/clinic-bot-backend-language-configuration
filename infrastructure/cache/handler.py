from typing import Any, Optional
from infrastructure.cache.provider import CacheProvider

class CacheHandler:
    """
    High-level handler to interact with the cache system.
    Delegates calls to the specific implementation provided by CacheProvider.
    """
    def __init__(self):
        self.cache = CacheProvider.get_cache()

    async def set_value(self, key: str, data: Any, ttl: int = 3600) -> bool:
        return await self.cache.set(key, data, ttl)

    async def get_value(self, key: str) -> Optional[Any]:
        return await self.cache.get(key)

    async def verify_key(self, key: str) -> bool:
        return await self.cache.has_key(key)

    async def remove_key(self, key: str) -> bool:
        return await self.cache.clear_by_key(key)

    async def clear_all(self) -> bool:
        return await self.cache.clear()

    async def close_connection(self):
        await self.cache.close()
