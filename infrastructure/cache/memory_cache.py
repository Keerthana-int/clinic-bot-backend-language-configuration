from typing import Any, Optional, Dict
from datetime import datetime, timedelta
from infrastructure.cache.interface import CacheInterface

class MemoryCache(CacheInterface):
    """
    In-memory fallback cache implementation. 
    Useful for local development without Redis.
    """
    def __init__(self):
        self._storage: Dict[str, Any] = {}
        self._ttls: Dict[str, datetime] = {}

    async def set(self, key: str, data: Any, ttl: int = 3600) -> bool:
        self._storage[key] = data
        self._ttls[key] = datetime.now() + timedelta(seconds=ttl)
        return True

    async def get(self, key: str) -> Optional[Any]:
        if key not in self._storage:
            return None
        if datetime.now() > self._ttls.get(key, datetime.max):
            self._storage.pop(key, None)
            self._ttls.pop(key, None)
            return None
        return self._storage.get(key)

    async def clear(self) -> bool:
        self._storage.clear()
        self._ttls.clear()
        return True

    async def clear_by_key(self, key: str) -> bool:
        if key in self._storage:
            self._storage.pop(key, None)
            self._ttls.pop(key, None)
            return True
        return False

    async def has_key(self, key: str) -> bool:
        if key not in self._storage:
            return False
        if datetime.now() > self._ttls.get(key, datetime.max):
            self._storage.pop(key, None)
            self._ttls.pop(key, None)
            return False
        return True

    async def close(self):
        """No persistent connection to close for in-memory cache."""
        pass
