from abc import ABC, abstractmethod
from typing import Any, Optional

class CacheInterface(ABC):
    """
    Abstract Base Class for Cache Implementations.
    Defines the standard interface for all cache providers.
    """

    @abstractmethod
    async def set(self, key: str, data: Any, ttl: int = 3600) -> bool:
        """
        Set a value in the cache.
        :param key: Cache key
        :param data: Data to store (will be JSON serialized/stringified as needed)
        :param ttl: Time to live in seconds (default 1 hour)
        :return: True if successful, False otherwise
        """
        pass

    @abstractmethod
    async def get(self, key: str) -> Optional[Any]:
        """
        Get a value from the cache.
        :param key: Cache key
        :return: Data if found, None otherwise
        """
        pass

    @abstractmethod
    async def clear(self) -> bool:
        """
        Clear all keys in the selected database/namespace.
        :return: True if successful
        """
        pass

    @abstractmethod
    async def clear_by_key(self, key: str) -> bool:
        """
        Delete a specific key from value.
        :param key: Cache key to delete
        :return: True if successful
        """
        pass

    @abstractmethod
    async def has_key(self, key: str) -> bool:
        """
        Check if a key exists.
        :param key: Cache key
        :return: True if exists, False otherwise
        """
        pass

    @abstractmethod
    async def close(self):
        """
        Close the connection to the cache provider.
        """
        pass
